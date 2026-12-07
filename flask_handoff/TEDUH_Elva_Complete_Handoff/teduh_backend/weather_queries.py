"""Nationwide location/time queries and optional BMKG refresh for Flask.
Transport references are optional; historical model labels are never invented.
"""
from pathlib import Path
from datetime import datetime,date,time as dtime,timedelta,timezone
from zoneinfo import ZoneInfo
from collections import Counter
import time,hashlib,json
from psycopg.rows import dict_row
from psycopg import sql
from .etl.teduh_bmkg_full_etl import transformed_rows
from .etl.prepare_nationwide_postgres import LOC,JABO_CITIES,signature
UTC=timezone.utc
BMKG_URL='https://api.bmkg.go.id/publik/prakiraan-cuaca'

def location(conn,adm4):
 with conn.cursor(row_factory=dict_row) as cur:
  cur.execute('''SELECT l.*,d.kecamatan,c.adm2,c.city,c.is_jabodetabek,p.adm1,p.province,
    EXISTS(SELECT 1 FROM teduh.stop_districts sd JOIN teduh.route_stops rs USING(stop_id)
           WHERE sd.adm3=l.adm3) AS has_transport_reference
    FROM teduh.locations l JOIN teduh.districts d USING(adm3)
    JOIN teduh.cities c USING(adm2) JOIN teduh.provinces p USING(adm1)
    WHERE l.adm4=%s''',(adm4,))
  row=cur.fetchone()
  if row:row['timezone_iana']=local_zone(row['location_timezone']).key
  return row

def search_locations(conn,query='',limit=20,offset=0):
 if not 1<=limit<=100 or not 0<=offset<=100000:raise ValueError('Invalid page size or offset.')
 q=query.strip()
 if len(q)>120:raise ValueError('Search text is too long.')
 pattern='%'+q.replace('\\','\\\\').replace('%','\\%').replace('_','\\_')+'%'
 with conn.cursor(row_factory=dict_row) as cur:
  cur.execute('''SELECT l.adm4,l.village,l.adm3,d.kecamatan,c.adm2,c.city,p.adm1,p.province,
      l.location_timezone,c.is_jabodetabek
    FROM teduh.locations l JOIN teduh.districts d USING(adm3)
    JOIN teduh.cities c USING(adm2) JOIN teduh.provinces p USING(adm1)
    WHERE %s='' OR l.adm4 ILIKE %s OR
      concat_ws(' ',l.village,d.kecamatan,c.city,p.province) ILIKE %s
    ORDER BY p.province,c.city,d.kecamatan,l.village,l.adm4 LIMIT %s OFFSET %s''',
    (q,pattern,pattern,limit+1,offset))
  rows=cur.fetchall()
 for row in rows[:limit]:row['timezone_iana']=local_zone(row['location_timezone']).key
 return {'locations':rows[:limit],'next_offset':offset+limit if len(rows)>limit else None}

def local_zone(value):
 return ZoneInfo({'+0700':'Asia/Jakarta','+0800':'Asia/Makassar','+0900':'Asia/Jayapura'}.get(value,value or 'Asia/Jakarta'))

def period_for_location(loc,date_text=None,from_time='00:00',until_time='00:00',start=None,end=None,now=None):
 if bool(start)!=bool(end):raise ValueError('Provide both start and end.')
 if start:
  a=datetime.fromisoformat(start.replace('Z','+00:00'));b=datetime.fromisoformat(end.replace('Z','+00:00'))
  if a.tzinfo is None or b.tzinfo is None:raise ValueError('Start and end must include a timezone offset.')
 else:
  tz=local_zone(loc['location_timezone']);day=date.fromisoformat(date_text) if date_text else (now or datetime.now(UTC)).astimezone(tz).date()
  a=datetime.combine(day,dtime.fromisoformat(from_time),tzinfo=tz)
  b=datetime.combine(day,dtime.fromisoformat(until_time),tzinfo=tz)
  if b<=a:b+=timedelta(days=1)
 if not timedelta(0)<b-a<=timedelta(days=7):raise ValueError('Choose a time range of up to seven days.')
 return a.astimezone(UTC),b.astimezone(UTC)

def forecast_rows(conn,adm4,start,end,as_of):
 # One latest applicable issue per request: do not combine differently spaced grids
 # from old and new issue versions into a misleading single-day sequence.
 with conn.cursor(row_factory=dict_row) as cur:
  cur.execute("""WITH chosen AS (
    SELECT i.issue_id FROM teduh.bmkg_archive_issues i
    WHERE i.adm4=%s AND i.analysis_date_utc<=%s
      AND (i.retrieved_at_utc IS NULL OR i.retrieved_at_utc<=%s)
      AND EXISTS(SELECT 1 FROM teduh.bmkg_archive_slots x
                 WHERE x.issue_id=i.issue_id AND x.valid_at_utc>=%s AND x.valid_at_utc<%s)
    ORDER BY i.analysis_date_utc DESC,i.last_seen_at_utc DESC NULLS LAST LIMIT 1)
    SELECT s.valid_at_utc,i.analysis_date_utc,i.last_seen_at_utc,i.last_checked_at_utc,
      s.temperature_c,s.humidity_pct,s.precipitation_raw,s.cloud_cover_pct,s.wind_speed_raw,
      s.wind_direction_deg,c.weather_code,c.weather_description_id,c.weather_description_en,
      d.direction_text AS wind_direction
    FROM chosen JOIN teduh.bmkg_archive_issues i USING(issue_id)
    JOIN teduh.bmkg_archive_slots s USING(issue_id)
    JOIN teduh.bmkg_conditions c USING(condition_id)
    LEFT JOIN teduh.bmkg_directions d ON d.direction_id=s.wind_direction_id
    WHERE s.valid_at_utc>=%s AND s.valid_at_utc<%s ORDER BY s.valid_at_utc""",
    (adm4,as_of,as_of,start,end,start,end))
  return cur.fetchall()

def _lookup(cur,table,idcol,columns,values):
 names=sql.SQL(',').join(map(sql.Identifier,columns))
 where=sql.SQL(' AND ').join(sql.SQL('{} IS NOT DISTINCT FROM %s').format(sql.Identifier(c)) for c in columns)
 cur.execute(sql.SQL('SELECT {} FROM {} WHERE {}').format(sql.Identifier(idcol),sql.Identifier('teduh',table),where),values)
 row=cur.fetchone()
 if row:return row[0]
 cur.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({}) ON CONFLICT ({}) DO NOTHING RETURNING {}')
  .format(sql.Identifier('teduh',table),names,sql.SQL(',').join(sql.Placeholder() for _ in columns),names,sql.Identifier(idcol)),values)
 row=cur.fetchone()
 if row:return row[0]
 cur.execute(sql.SQL('SELECT {} FROM {} WHERE {}').format(sql.Identifier(idcol),sql.Identifier('teduh',table),where),values)
 return cur.fetchone()[0]

def store_clean_forecast(cur,rows):
 """Preserve Keshia's cleaned fields; append distinct issues/slots, never erase history."""
 if not rows:raise ValueError('BMKG returned no valid forecast slots.')
 r=rows[0];adm4=r['adm4'];city=r['adm2']
 cur.execute('INSERT INTO teduh.provinces VALUES(%s,%s) ON CONFLICT(adm1) DO UPDATE SET province=EXCLUDED.province',(r['adm1'],r['province']))
 cur.execute('INSERT INTO teduh.cities VALUES(%s,%s,%s,%s) ON CONFLICT(adm2) DO UPDATE SET adm1=EXCLUDED.adm1,city=EXCLUDED.city',
             (city,r['adm1'],r['city'],city.startswith('31.') or city in JABO_CITIES))
 cur.execute('INSERT INTO teduh.districts(adm3,adm2,kecamatan,city) VALUES(%s,%s,%s,%s) ON CONFLICT(adm3) DO UPDATE SET adm2=EXCLUDED.adm2,kecamatan=EXCLUDED.kecamatan,city=EXCLUDED.city',
             (r['adm3'],city,r['district'],r['city']))
 cur.execute('''INSERT INTO teduh.locations VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(adm4) DO UPDATE SET
    adm3=EXCLUDED.adm3,village=EXCLUDED.village,latitude=EXCLUDED.latitude,longitude=EXCLUDED.longitude,location_timezone=EXCLUDED.location_timezone''',
    (adm4,r['adm3'],r['village'],r['latitude'] if r['latitude']!='' else None,r['longitude'] if r['longitude']!='' else None,r['location_timezone']))
 loc=tuple(str(r[k]) for k in LOC);sig=signature(loc)
 columns=['location_signature',*LOC]
 cur.execute(sql.SQL('INSERT INTO teduh.bmkg_location_versions ({}) VALUES ({}) ON CONFLICT(location_signature) DO NOTHING RETURNING location_version_id')
  .format(sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(sql.Placeholder() for _ in columns)),
  [sig,*[None if r[k]=='' else r[k] for k in LOC]])
 result=cur.fetchone()
 if result:version=result[0]
 else:
  cur.execute('SELECT location_version_id FROM teduh.bmkg_location_versions WHERE location_signature=%s',(sig,));version=cur.fetchone()[0]
 cur.execute('''INSERT INTO teduh.bmkg_archive_issues(location_version_id,source_id,adm4,analysis_date_raw,analysis_date_utc,
  retrieved_at_utc,last_seen_at_utc,scope,source,last_checked_at_utc)
  VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,CURRENT_TIMESTAMP)
  ON CONFLICT(adm4,analysis_date_utc) DO UPDATE SET last_checked_at_utc=CURRENT_TIMESTAMP RETURNING issue_id''',
  (version,*[r[k] or None for k in ['source_id','adm4','analysis_date_raw','analysis_date_utc','retrieved_at_utc','last_seen_at_utc','scope','source']]))
 issue_id=cur.fetchone()[0];values=[];cache={}
 def get(table,idcol,cols,vals):
  key=(table,tuple(vals))
  if key not in cache:cache[key]=_lookup(cur,table,idcol,cols,vals)
  return cache[key]
 for r in rows:
  condition=get('bmkg_conditions','condition_id',['weather_code','weather_description_id','weather_description_en'],
                [r[k] or None for k in ['weather_code','weather_description_id','weather_description_en']])
  wind=get('bmkg_directions','direction_id',['direction_text'],[r['wind_direction']]) if r['wind_direction'] else None
  to=get('bmkg_directions','direction_id',['direction_text'],[r['wind_direction_to']]) if r['wind_direction_to'] else None
  vis=get('bmkg_visibility_texts','visibility_text_id',['visibility_text'],[r['visibility_text']]) if r['visibility_text'] else None
  numbers=[]
  for k in ['temperature_c','precipitation_raw','wind_speed_raw','visibility_raw','humidity_pct','cloud_cover_pct','wind_direction_deg']:
   val=r[k] if r[k]!='' else None
   if k in ('humidity_pct','cloud_cover_pct','wind_direction_deg') and val is not None:
    if not float(val).is_integer():raise ValueError('Unexpected fractional percentage/direction from source.')
    val=int(val)
   numbers.append(val)
  values.append((issue_id,r['valid_at_utc'],*numbers,condition,wind,to,vis))
 cur.executemany('''INSERT INTO teduh.bmkg_archive_slots VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON CONFLICT(issue_id,valid_at_utc) DO NOTHING''',values)
 return len(values)

def refresh_location(conn,adm4):
 """One public BMKG request. A transaction lock and pause limit requests across workers."""
 import requests
 with conn.transaction():
  with conn.cursor() as cur:
   cur.execute('SELECT pg_advisory_xact_lock(5400,60)')
   try:
    response=requests.get(BMKG_URL,params={'adm4':adm4},timeout=20,headers={'User-Agent':'TEDUH student weather application'})
    response.raise_for_status();payload=response.json();raw_issue=None
    for block in payload.get('data',[]):
     for day in block.get('cuaca',[]):
      for slot in day:
       if slot.get('analysis_date'):raw_issue=slot['analysis_date'];break
      if raw_issue:break
     if raw_issue:break
    if not raw_issue:raise ValueError('No forecast issue time in source response.')
    now=datetime.now(UTC)
    doc={'_id':f'bmkg-live:{adm4}:{raw_issue}','adm4':adm4,'analysis_date_raw':raw_issue,
         'first_retrieved_at':now,'last_seen_at':now,'scope':'on_demand','source':'BMKG','payload':payload}
    rows=list(transformed_rows(doc,Counter()))
    if any(r['adm4']!=adm4 for r in rows):raise ValueError('Source returned a different location.')
    return store_clean_forecast(cur,rows)
   finally:
    time.sleep(1.05)

def get_weather(conn,adm4,start,end,refresh=True,as_of=None):
 now=as_of or datetime.now(UTC)
 if start.tzinfo is None or end.tzinfo is None or not timedelta(0)<end-start<=timedelta(days=7):
  raise ValueError('Use a timezone-aware time range of up to seven days.')
 loc=location(conn,adm4)
 if not loc:raise LookupError('Location not found.')
 rows=forecast_rows(conn,adm4,start,end,now);refresh_status='not_needed'
 if refresh and end>now and start<=now+timedelta(days=3):
  future_rows=[r for r in rows if r['valid_at_utc']>=now]
  old=not future_rows or min(r['analysis_date_utc'] for r in future_rows)<now-timedelta(hours=6)
  recently_checked=False
  if old:
   with conn.cursor(row_factory=dict_row) as cur:
    cur.execute('SELECT MAX(last_checked_at_utc) AS checked FROM teduh.bmkg_archive_issues WHERE adm4=%s AND analysis_date_utc<=%s',(adm4,now))
    checked=cur.fetchone()['checked']
    recently_checked=bool(checked and checked>now-timedelta(minutes=10))
  if old and not recently_checked:
   try:refresh_location(conn,adm4);refresh_status='updated'
   except Exception as exc:
    import logging
    logging.getLogger(__name__).warning('BMKG refresh failed (%s)',type(exc).__name__)
    refresh_status='source_unavailable'
   rows=forecast_rows(conn,adm4,start,end,datetime.now(UTC))
 tz=local_zone(loc['location_timezone']);forecasts=[]
 for row in rows:
  item={k:(v.isoformat() if isinstance(v,datetime) else v) for k,v in row.items() if k!='last_checked_at_utc'}
  item['valid_at_local']=row['valid_at_utc'].astimezone(tz).isoformat();forecasts.append(item)
 supported=loc['is_jabodetabek'] and loc['has_transport_reference']
 future_rows=[r for r in rows if r['valid_at_utc']>=now]
 stale=end>now and any(r['analysis_date_utc']<now-timedelta(hours=36) for r in future_rows)
 return {'source':'BMKG','source_url':'https://data.bmkg.go.id/prakiraan-cuaca/',
  'location':loc,'period_start_utc':start.isoformat(),'period_end_utc':end.isoformat(),'is_historical':end<=now,
  'status':'ok' if rows else 'no_forecast','forecasts':forecasts,'refresh_status':refresh_status,'is_stale':stale,
  'message':None if rows else 'No forecast is available for this location and selected time period.',
  'transport':{'route_reference_available':True,'prediction':None} if supported else None,
  'transport_message':'Transport predictions have not been connected yet.' if supported else 'Transport advice is not available for this location yet.'}
