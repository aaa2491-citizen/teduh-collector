"""TEDUH reusable Flask blueprints. No training, database writes or servers on import."""
from pathlib import Path
from datetime import datetime,timezone
from collections import OrderedDict
from threading import RLock
from contextlib import contextmanager
import os,time,copy
import psycopg
from psycopg.rows import dict_row
from dotenv import dotenv_values
from flask import Flask,Blueprint,current_app,jsonify,request
from .weather_queries import search_locations,location,period_for_location,get_weather
from .teduh_ridership import RidershipPredictor

PACKAGE=Path(__file__).resolve().parent

class TTLCache:
    def __init__(self,maxsize=256):self.values=OrderedDict();self.lock=RLock();self.maxsize=maxsize
    def get_or_set(self,key,ttl,load):
        with self.lock:
            entry=self.values.get(key)
            if entry and entry[0]>time.monotonic():
                self.values.move_to_end(key);return copy.deepcopy(entry[1])
        value=load()
        with self.lock:
            self.values[key]=(time.monotonic()+ttl,copy.deepcopy(value));self.values.move_to_end(key)
            while len(self.values)>self.maxsize:self.values.popitem(last=False)
        return value

def create_backend_blueprint(model_path=None):
    api=Blueprint('teduh_backend',__name__)
    predictor=RidershipPredictor(model_path or PACKAGE/'teduh_ridership_model.json')
    cache=TTLCache()
    @contextmanager
    def connect():
        url=current_app.config.get('TEDUH_DATABASE_URL')
        if not url:raise psycopg.OperationalError('Database configuration is missing.')
        # Pooled Neon connections reject startup 'options'; use a transaction
        # so SET LOCAL applies to the same backend and never leaks to other clients.
        with psycopg.connect(url,autocommit=True,connect_timeout=15) as conn:
            with conn.transaction():
                conn.execute('SET LOCAL statement_timeout = 10000')
                conn.execute('SET LOCAL lock_timeout = 3000')
                yield conn
    def db_error():return jsonify(status='unavailable',error='Database service is temporarily unavailable. Try again shortly.'),503
    @api.get('/locations')
    def locations():
        try:
            q=request.args.get('q','');limit=int(request.args.get('limit',20));offset=int(request.args.get('offset',0))
            def load():
                with connect() as conn:return search_locations(conn,q,limit,offset)
            return jsonify(cache.get_or_set(('locations',q,limit,offset),600,load))
        except ValueError:return jsonify(error='Use a valid search, limit 1–100 and offset 0–100000.'),400
        except psycopg.Error:return db_error()
    @api.get('/weather')
    def weather():
        adm4=request.args.get('adm4','').strip()
        if not adm4:return jsonify(error='Select a location ADM4.'),400
        try:
            args={k:request.args.get(k) for k in ('date','from','until','start','end')}
            key=('weather',adm4,tuple(args.items()),bool(current_app.config.get('TEDUH_REFRESH_WEATHER',False)))
            def load():
                with connect() as conn:
                    loc=location(conn,adm4)
                    if not loc:raise LookupError('Unknown location.')
                    a,b=period_for_location(loc,args['date'],args['from'] or '00:00',args['until'] or '00:00',args['start'],args['end'])
                    now=datetime.now(timezone.utc);historical=b<=now
                    # Historical forecast replay: only use issues available by window start.
                    result=get_weather(conn,adm4,a,b,refresh=(not historical and current_app.config.get('TEDUH_REFRESH_WEATHER',False)),as_of=a if historical else now)
                    result['is_historical']=historical
                    if historical:result['is_stale']=False
                    result['data_kind']='archived_forecast' if historical else 'forecast'
                    result['forecast_selection']='latest_applicable_single_issue'
                    result['forecast_as_of_utc']=(a if historical else now).isoformat()
                    result['transport']=({'route_reference_available':bool(loc['has_transport_reference']),
                                          'ridership_endpoint':'/api/ridership',
                                          'scope':'daily_network','estimate_status':'experimental'}
                                         if loc['is_jabodetabek'] and loc['has_transport_reference'] else None)
                    result['transport_message']=('Daily ridership context is available separately; it is not route/hour occupancy.' if result['transport'] else 'Transport context is unavailable here; nationwide weather remains available.')
                    return result
            # Cache prevents repeat BMKG/DB calls during UI selection. Unknown/malformed requests aren't cached.
            return jsonify(cache.get_or_set(key,120,load))
        except LookupError:return jsonify(error='Location not found.'),404
        except (ValueError,TypeError):return jsonify(error='Choose a valid local date/time window of up to seven days.'),400
        except psycopg.Error:return db_error()
    @api.get('/ridership')
    def ridership():
        try:
            result=predictor.predict(request.args.get('date',''))
            adm4=request.args.get('adm4','').strip()
            if adm4:
                def load():
                    with connect() as conn:return location(conn,adm4)
                loc=cache.get_or_set(('location',adm4),600,load)
                if not loc:return jsonify(error='Location not found.'),404
                if not loc['is_jabodetabek'] or not loc['has_transport_reference']:
                    return jsonify(date=result['date'],status='unavailable',modes=[],message='Transport context is not supported at this location.'),200
                result['selected_adm4']=adm4
            result['geographic_scope_note']='Jakarta-reported network ridership context; route applicability must be checked separately.'
            return jsonify(result)
        except (ValueError,TypeError):return jsonify(error='Supply date as YYYY-MM-DD.'),400
        except psycopg.Error:return db_error()
    @api.get('/routes')
    def routes():
        origin=request.args.get('origin_adm4','').strip();destination=request.args.get('destination_adm4','').strip()
        if not origin or not destination:return jsonify(error='Provide origin_adm4 and destination_adm4.'),400
        try:
            def load():
                with connect() as conn:
                    a=location(conn,origin);b=location(conn,destination)
                    if not a or not b:raise LookupError('Unknown location.')
                    with conn.cursor(row_factory=dict_row) as cur:
                        cur.execute('''SELECT a.route_id,a.route_short_name,a.route_long_name,a.transport_mode,
                          a.kecamatan AS origin_district,b.kecamatan AS destination_district,
                          r.source_status,r.license_status,r.capacity_passengers,r.capacity_status
                          FROM teduh.route_districts a JOIN teduh.route_districts b USING(route_id)
                          JOIN teduh.transit_routes r ON r.route_id=a.route_id
                          WHERE a.adm3=%s AND b.adm3=%s ORDER BY a.route_short_name,a.route_id LIMIT 100''',(a['adm3'],b['adm3']))
                        candidates=cur.fetchall()
                    return {'origin_adm4':origin,'destination_adm4':destination,'status':'static_candidates' if candidates else 'no_direct_district_match',
                      'routes':candidates,'scope':'district_coverage_reference',
                      'message':'District coverage only. Exact stops, direction, transfers, service date and current operations are not verified. Empty list does not prove no journey exists.'}
            return jsonify(cache.get_or_set(('routes',origin,destination),1800,load))
        except LookupError:return jsonify(error='Location not found.'),404
        except psycopg.Error:return db_error()
    @api.get('/health')
    def health():return jsonify(status='ok',model_version=predictor.bundle['model_version'],database_checked=False)
    @api.get('/ready')
    def ready():
        try:
            with connect() as conn:
                conn.execute('SELECT 1').fetchone()
            return jsonify(status='ok',database='reachable',model='loaded')
        except psycopg.Error:return db_error()
    return api

def configure_backend(app,env_dir=None,model_path=None):
    """Call once inside Elva's app factory, after applying her existing config."""
    root=Path(env_dir) if env_dir else Path(app.root_path)
    settings={**dotenv_values(root/'.env'),**dotenv_values(root/'.env.local'),**os.environ}
    if not app.config.get('TEDUH_DATABASE_URL'):
        app.config['TEDUH_DATABASE_URL']=settings.get('DATABASE_URL') or settings.get('DATABASE_URL_UNPOOLED')
    if 'TEDUH_REFRESH_WEATHER' not in app.config:
        app.config['TEDUH_REFRESH_WEATHER']=str(settings.get('TEDUH_REFRESH_WEATHER','false')).lower()=='true'
    app.register_blueprint(create_backend_blueprint(model_path),url_prefix='/api')
    return app

def create_app():
    return configure_backend(Flask(__name__),env_dir=PACKAGE.parent)
