"""MongoDB -> Keshia's unchanged cleaner -> existing normalized Neon archive.
Default: dry run. --apply commits incremental batches. No deletes, migrations or BMKG calls.
"""
from pathlib import Path
from datetime import datetime,timedelta,timezone
from collections import Counter
import argparse,os,json,hashlib
import psycopg
from psycopg import sql
from dotenv import dotenv_values
from pymongo import MongoClient
from pymongo.errors import OperationFailure
import certifi
from teduh_bmkg_full_etl import transformed_rows,FIELDS
ROOT=Path(__file__).resolve().parent.parent
LOC=['adm1','adm2','adm3','adm4','province','city','district','village','latitude','longitude','location_timezone']

def clean(doc,counts):
    rows=list(transformed_rows(doc,counts))
    for r in rows:
        for k in ['adm1','adm2','adm3','adm4','source_id','analysis_date_utc','valid_at_utc','last_seen_at_utc']:
            if r[k] in ('',None):raise ValueError('Missing required source field: '+k)
        for k in ['humidity_pct','cloud_cover_pct','wind_direction_deg']:
            if r[k] not in ('',None):
                if not float(r[k]).is_integer():raise ValueError('Fractional percentage/direction')
                r[k]=int(r[k])
        r['location_signature']=hashlib.sha256(json.dumps(tuple('' if r[k] is None else str(r[k]) for k in LOC),ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    if not rows:raise ValueError('Source document produced no valid rows')
    return rows

def merge(conn,rows):
    if not rows:return 0
    with conn.transaction():
        with conn.cursor() as c:
            c.execute('SET LOCAL lock_timeout=15000');c.execute('SET LOCAL statement_timeout=120000')
            c.execute('SELECT pg_advisory_xact_lock(5400,61)')
            c.execute('CREATE TEMP TABLE incoming ON COMMIT DROP AS SELECT * FROM public.bmkg_forecasts_clean WITH NO DATA')
            c.execute('ALTER TABLE incoming ADD COLUMN location_signature TEXT')
            names=[*FIELDS,'location_signature']
            with c.copy(sql.SQL('COPY incoming ({}) FROM STDIN').format(sql.SQL(',').join(map(sql.Identifier,names)))) as cp:
                for r in rows:cp.write_row(tuple(None if r[k]=='' else r[k] for k in names))
            c.execute('''CREATE TEMP TABLE fresh ON COMMIT DROP AS SELECT DISTINCT ON(adm4,analysis_date_utc,valid_at_utc) * FROM incoming ORDER BY adm4,analysis_date_utc,valid_at_utc,last_seen_at_utc DESC''')
            for table,key,columns,selection in [
              ('provinces','adm1','adm1,province','adm1,province'),
              ('cities','adm2','adm2,adm1,city,is_jabodetabek',"adm2,adm1,city,(adm2 LIKE '31.%' OR adm2 IN ('32.01','32.16','32.71','32.75','32.76','36.03','36.71','36.74'))"),
              ('districts','adm3','adm3,adm2,kecamatan,city','adm3,adm2,district,city')]:
                c.execute(sql.SQL('INSERT INTO teduh.{} ({}) SELECT DISTINCT ON({}) {} FROM fresh ORDER BY {},analysis_date_utc DESC ON CONFLICT({}) DO NOTHING').format(sql.Identifier(table),sql.SQL(columns),sql.Identifier(key),sql.SQL(selection),sql.Identifier(key),sql.Identifier(key)))
            c.execute('''INSERT INTO teduh.locations(adm4,adm3,village,latitude,longitude,location_timezone)
              SELECT DISTINCT ON(adm4) adm4,adm3,village,latitude,longitude,location_timezone FROM fresh
              ORDER BY adm4,analysis_date_utc DESC,last_seen_at_utc DESC ON CONFLICT(adm4) DO NOTHING''')
            c.execute(sql.SQL('INSERT INTO teduh.bmkg_location_versions(location_signature,{}) SELECT DISTINCT location_signature,{} FROM fresh ON CONFLICT(location_signature) DO NOTHING').format(sql.SQL(',').join(map(sql.Identifier,LOC)),sql.SQL(',').join(map(sql.Identifier,LOC))))
            c.execute('CREATE TEMP TABLE accepted(issue_id BIGINT PRIMARY KEY) ON COMMIT DROP')
            c.execute('''WITH upserted AS (
              INSERT INTO teduh.bmkg_archive_issues AS old(location_version_id,source_id,adm4,analysis_date_raw,analysis_date_utc,retrieved_at_utc,last_seen_at_utc,scope,source)
              SELECT DISTINCT ON(r.adm4,r.analysis_date_utc) v.location_version_id,r.source_id,r.adm4,r.analysis_date_raw,r.analysis_date_utc,r.retrieved_at_utc,r.last_seen_at_utc,r.scope,r.source
              FROM fresh r JOIN teduh.bmkg_location_versions v USING(location_signature)
              ORDER BY r.adm4,r.analysis_date_utc,r.last_seen_at_utc DESC
              ON CONFLICT(adm4,analysis_date_utc) DO UPDATE SET last_seen_at_utc=EXCLUDED.last_seen_at_utc,
                location_version_id=EXCLUDED.location_version_id,retrieved_at_utc=LEAST(old.retrieved_at_utc,EXCLUDED.retrieved_at_utc)
              WHERE old.last_seen_at_utc IS NULL OR EXCLUDED.last_seen_at_utc>=old.last_seen_at_utc RETURNING issue_id)
              INSERT INTO accepted SELECT issue_id FROM upserted''')
            c.execute('''INSERT INTO teduh.bmkg_conditions(weather_code,weather_description_id,weather_description_en)
              SELECT DISTINCT weather_code,weather_description_id,weather_description_en FROM fresh ON CONFLICT DO NOTHING''')
            c.execute('''INSERT INTO teduh.bmkg_directions(direction_text)
              SELECT wind_direction FROM fresh WHERE wind_direction IS NOT NULL UNION SELECT wind_direction_to FROM fresh WHERE wind_direction_to IS NOT NULL ON CONFLICT DO NOTHING''')
            c.execute('''INSERT INTO teduh.bmkg_visibility_texts(visibility_text)
              SELECT DISTINCT visibility_text FROM fresh WHERE visibility_text IS NOT NULL ON CONFLICT DO NOTHING''')
            c.execute('''INSERT INTO teduh.bmkg_archive_slots AS old(issue_id,valid_at_utc,temperature_c,precipitation_raw,wind_speed_raw,visibility_raw,humidity_pct,cloud_cover_pct,wind_direction_deg,condition_id,wind_direction_id,wind_direction_to_id,visibility_text_id)
              SELECT i.issue_id,r.valid_at_utc,r.temperature_c,r.precipitation_raw,r.wind_speed_raw,r.visibility_raw,r.humidity_pct,r.cloud_cover_pct,r.wind_direction_deg,c.condition_id,d.direction_id,dt.direction_id,v.visibility_text_id
              FROM fresh r JOIN teduh.bmkg_archive_issues i ON i.adm4=r.adm4 AND i.analysis_date_utc=r.analysis_date_utc JOIN accepted a USING(issue_id)
              JOIN teduh.bmkg_conditions c ON c.weather_code IS NOT DISTINCT FROM r.weather_code AND c.weather_description_id IS NOT DISTINCT FROM r.weather_description_id AND c.weather_description_en IS NOT DISTINCT FROM r.weather_description_en
              LEFT JOIN teduh.bmkg_directions d ON d.direction_text=r.wind_direction LEFT JOIN teduh.bmkg_directions dt ON dt.direction_text=r.wind_direction_to
              LEFT JOIN teduh.bmkg_visibility_texts v ON v.visibility_text=r.visibility_text WHERE r.last_seen_at_utc>=i.last_seen_at_utc
              ON CONFLICT(issue_id,valid_at_utc) DO UPDATE SET temperature_c=EXCLUDED.temperature_c,precipitation_raw=EXCLUDED.precipitation_raw,
              wind_speed_raw=EXCLUDED.wind_speed_raw,visibility_raw=EXCLUDED.visibility_raw,humidity_pct=EXCLUDED.humidity_pct,cloud_cover_pct=EXCLUDED.cloud_cover_pct,
              wind_direction_deg=EXCLUDED.wind_direction_deg,condition_id=EXCLUDED.condition_id,wind_direction_id=EXCLUDED.wind_direction_id,
              wind_direction_to_id=EXCLUDED.wind_direction_to_id,visibility_text_id=EXCLUDED.visibility_text_id''')
            return c.rowcount

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--apply',action='store_true');p.add_argument('--lookback-hours',type=int,default=48)
    p.add_argument('--limit-documents',type=int,default=0);p.add_argument('--batch-documents',type=int,default=500);p.add_argument('--report',type=Path,default=ROOT/'outputs/neon_sync_report.json');a=p.parse_args()
    if not 1<=a.lookback_hours<=336 or a.batch_documents<1 or a.limit_documents<0:p.error('Use lookback 1–336 hours, positive batch size, nonnegative limit.')
    env={**dotenv_values(ROOT/'.env'),**dotenv_values(ROOT/'.env.local'),**os.environ}
    now=datetime.now(timezone.utc);start=now-timedelta(hours=a.lookback_hours);counts=Counter();pg=None
    report={'started_at_utc':now.isoformat(),'source_since_utc':start.isoformat(),'database_writes_enabled':a.apply,'source_limit_documents':a.limit_documents,'scope':'nationwide','target':'normalized BMKG archive','cleaner_sha256':hashlib.sha256(Path(__file__).with_name('teduh_bmkg_full_etl.py').read_bytes()).hexdigest()}
    try:
        if a.apply:
            pg=psycopg.connect(env['DATABASE_URL_UNPOOLED'],connect_timeout=20,autocommit=True)
            if pg.execute('SELECT current_database()').fetchone()[0]!='apan5400-teduh':raise ValueError('Wrong destination database')
            if pg.execute("SELECT to_regclass('teduh.bmkg_archive_slots')").fetchone()[0] is None:raise ValueError('Normalized schema missing')
        with MongoClient(env['MONGO_URI'],tlsCAFile=certifi.where(),serverSelectionTimeoutMS=20000,tz_aware=True) as mongo:
            # No server-side sort: Atlas Flex may reject an unindexed sort (code 292).
            # Timestamp checks in merge() prevent older records overwriting newer ones.
            cursor=mongo['teduh_raw']['bmkg_forecasts'].find({'last_seen_at':{'$gte':start,'$lte':now}}).batch_size(a.batch_documents)
            if a.limit_documents:cursor=cursor.limit(a.limit_documents)
            rows=[];docs=0;latest=None
            for doc in cursor:
                cleaned=clean(doc,counts);counts['documents_read']+=1;counts['cleaned_rows']+=len(cleaned)
                latest=max(latest or cleaned[0]['analysis_date_utc'],cleaned[0]['analysis_date_utc']);rows.extend(cleaned);docs+=1
                if docs>=a.batch_documents:
                    if pg:counts['slots_touched']+=merge(pg,rows);counts['batches_committed']+=1
                    rows=[];docs=0
            if rows and pg:counts['slots_touched']+=merge(pg,rows);counts['batches_committed']+=1
            report['latest_source_issue_utc']=latest
        report['status']='success' if counts['documents_read'] else 'no_source_updates'
    except Exception as exc:
        report['status']='failed';report['error_type']=type(exc).__name__
        if isinstance(exc,psycopg.Error):report['sqlstate']=exc.sqlstate
        if isinstance(exc,OperationFailure):
            report['mongo_error_code']=exc.code
            report['mongo_error_name']=(exc.details or {}).get('codeName')
    finally:
        if pg:pg.close()
    if 'rows_written' in counts:counts['cleaner_rows_yielded']=counts.pop('rows_written')
    report.update(completed_at_utc=datetime.now(timezone.utc).isoformat(),metrics=dict(counts))
    a.report.parent.mkdir(parents=True,exist_ok=True);a.report.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
    if report['status']=='failed':raise SystemExit(1)
if __name__=='__main__':main()
