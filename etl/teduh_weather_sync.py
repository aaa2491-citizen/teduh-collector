"""TEDUH nationwide current BMKG forecast ETL: MongoDB -> PostgreSQL.

Anne's collector populates teduh_raw.bmkg_forecasts. This script NEVER calls BMKG.
It keeps today's and tomorrow's forecast periods in each location's local
Indonesian timezone (WIB/WITA/WIT), choosing the most recently issued forecast
for each (adm4, valid_at_utc). A PostgreSQL snapshot is replaced atomically.

Usage, from repository root:
  python etl/teduh_weather_sync.py --dry-run
  python etl/teduh_weather_sync.py                 # requires Mita-approved DATABASE_URL

Note: Anne's nationwide collection is a rolling sweep, NOT all villages fresh
at once. This uses all available retained MongoDB records, and reports issue/
retrieval freshness rather than imposing a Jakarta-style 36-hour cutoff.
The number of forecastable locations can be lower than all Indonesia villages.
"""
import argparse
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc
TABLE = 'public.bmkg_current_forecasts'
FIELDS = [
    'source_id','adm1','adm2','adm3','adm4','province','city','district',
    'village','latitude','longitude','location_timezone','scope','source',
    'analysis_date_raw','analysis_date_utc','retrieved_at_utc','last_seen_at_utc',
    'valid_at_utc','temperature_c','precipitation_raw','humidity_pct',
    'cloud_cover_pct','wind_speed_raw','wind_direction_deg','wind_direction',
    'wind_direction_to','visibility_raw','visibility_text','weather_code',
    'weather_description_id','weather_description_en',
]
TIMES = {'analysis_date_utc','retrieved_at_utc','last_seen_at_utc','valid_at_utc'}
NUMBERS = {'latitude','longitude','temperature_c','precipitation_raw','humidity_pct',
           'cloud_cover_pct','wind_speed_raw','wind_direction_deg'}
TIMEZONES = {
    'wib': 'Asia/Jakarta', 'wita': 'Asia/Makassar', 'wit': 'Asia/Jayapura',
    'asia/jakarta':'Asia/Jakarta', 'asia/makassar':'Asia/Makassar',
    'asia/jayapura':'Asia/Jayapura',
    'utc+7':'Asia/Jakarta','utc+8':'Asia/Makassar','utc+9':'Asia/Jayapura',
    'utc+07:00':'Asia/Jakarta','utc+08:00':'Asia/Makassar','utc+09:00':'Asia/Jayapura',
    '+07:00':'Asia/Jakarta','+08:00':'Asia/Makassar','+09:00':'Asia/Jayapura',
    '7':'Asia/Jakarta','8':'Asia/Makassar','9':'Asia/Jayapura',
}


def iso_utc(value, bson=False):
    if value is None or value == '':
        return ''
    try:
        dt = datetime.fromisoformat(value.strip().replace('Z', '+00:00')) if isinstance(value,str) else value
        if not isinstance(dt,datetime):
            return ''
        if dt.tzinfo is None:
            if not bson:
                return ''
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat(timespec='seconds').replace('+00:00','Z')
    except ValueError:
        return ''


def txt(value):
    return value.strip() if isinstance(value,str) else ('' if value is None else str(value))


def number(value, minimum=None, maximum=None):
    if value is None or value == '' or isinstance(value,bool):
        return None
    try:
        v=float(value)
        if not (-float('inf') < v < float('inf')):
            return None
        if minimum is not None and v<minimum or maximum is not None and v>maximum:
            return None
        return v
    except (ValueError,TypeError,OverflowError):
        return None


def location_zone(value):
    """Only accept an explicit Indonesian timezone; never silently assume WIB."""
    if isinstance(value, (int,float)) and value in (7,8,9):
        value=str(int(value))
    return TIMEZONES.get(txt(value).lower())


def local_window(now_utc, tz_name):
    z=ZoneInfo(tz_name)
    today=now_utc.astimezone(z).date()
    start=datetime.combine(today, datetime.min.time(), tzinfo=z)
    end=start+timedelta(days=2)
    return start.astimezone(UTC),end.astimezone(UTC)


def clean_doc(doc, now_utc, counts):
    issue=iso_utc(doc.get('analysis_date'),bson=True) or iso_utc(doc.get('analysis_date_raw'))
    if not issue:
        counts['missing_issue_time']+=1
        return
    payload=doc.get('payload') or {}
    if not isinstance(payload,dict) or not isinstance(payload.get('data'),list):
        counts['invalid_payload']+=1
        return
    last_seen=iso_utc(doc.get('last_seen_at'),bson=True)
    first_seen=iso_utc(doc.get('first_retrieved_at'),bson=True)
    unique=set()
    for block in payload['data']:
        if not isinstance(block,dict):
            continue
        loc=block.get('lokasi') or payload.get('lokasi') or {}
        if not isinstance(loc,dict):
            continue
        adm4=txt(loc.get('adm4') or doc.get('adm4'))
        if not adm4:
            continue
        zone=location_zone(loc.get('timezone') or payload.get('timezone') or doc.get('timezone'))
        if not zone:
            counts['locations_missing_valid_timezone']+=1
            continue
        start,end=local_window(now_utc,zone)
        groups=block.get('cuaca') or []
        if not isinstance(groups,list):
            continue
        for group in groups:
            if not isinstance(group,list):
                continue
            for slot in group:
                if not isinstance(slot,dict):
                    continue
                valid=iso_utc(slot.get('datetime'))
                if not valid:
                    counts['invalid_valid_time']+=1
                    continue
                when=datetime.fromisoformat(valid.replace('Z','+00:00'))
                if not(start<=when<end):
                    continue
                key=adm4,valid
                if key in unique:
                    continue
                unique.add(key)
                yield {
                    'source_id':str(doc.get('_id','')),
                    'adm1':txt(loc.get('adm1')),'adm2':txt(loc.get('adm2')),
                    'adm3':txt(loc.get('adm3')),'adm4':adm4,
                    'province':txt(loc.get('provinsi')),'city':txt(loc.get('kotkab')),
                    'district':txt(loc.get('kecamatan')),'village':txt(loc.get('desa')),
                    'latitude':number(loc.get('lat'),-90,90),
                    'longitude':number(loc.get('lon'),-180,180),
                    'location_timezone':zone,'scope':txt(doc.get('scope')),
                    'source':txt(doc.get('source')) or 'BMKG',
                    'analysis_date_raw':txt(doc.get('analysis_date_raw')),
                    'analysis_date_utc':issue,'retrieved_at_utc':first_seen,
                    'last_seen_at_utc':last_seen,'valid_at_utc':valid,
                    'temperature_c':number(slot.get('t'),-100,70),
                    'precipitation_raw':number(slot.get('tp'),0),
                    'humidity_pct':number(slot.get('hu'),0,100),
                    'cloud_cover_pct':number(slot.get('tcc'),0,100),
                    'wind_speed_raw':number(slot.get('ws'),0),
                    'wind_direction_deg':number(slot.get('wd_deg'),0,360),
                    'wind_direction':txt(slot.get('wd')),
                    'wind_direction_to':txt(slot.get('wd_to')),
                    'visibility_raw':number(slot.get('vs'),0),
                    'visibility_text':txt(slot.get('vs_text')),
                    'weather_code':txt(slot.get('weather')),
                    'weather_description_id':txt(slot.get('weather_desc')),
                    'weather_description_en':txt(slot.get('weather_desc_en')),
                }


def select_current(docs, now_utc):
    counts=Counter()
    winners={}
    for doc in docs:
        counts['documents']+=1
        for row in clean_doc(doc,now_utc,counts):
            counts['candidate_rows']+=1
            key=(row['adm4'],row['valid_at_utc'])
            rank=(row['analysis_date_utc'],row['last_seen_at_utc'])
            prev=winners.get(key)
            if prev is None or rank>(prev['analysis_date_utc'],prev['last_seen_at_utc']):
                winners[key]=row
    return list(winners.values()),counts


def pg_type(field):
    return 'TIMESTAMPTZ' if field in TIMES else 'DOUBLE PRECISION' if field in NUMBERS else 'TEXT'


def create_sql():
    columns=',\n'.join(f'"{f}" {pg_type(f)}'+(' NOT NULL' if f in ('adm4','valid_at_utc') else '') for f in FIELDS)
    return f'CREATE TABLE IF NOT EXISTS {TABLE} (\n{columns},\nPRIMARY KEY (adm4, valid_at_utc)\n)'


def publish(conn,rows):
    """Transactionally replace current forecast snapshot, after coverage checks."""
    cols=', '.join(f'"{f}"' for f in FIELDS)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(create_sql())
            cur.execute(f'CREATE TEMP TABLE bmkg_refresh_stage (LIKE {TABLE}) ON COMMIT DROP')
            with cur.copy(f'COPY bmkg_refresh_stage ({cols}) FROM STDIN') as cp:
                for row in rows:
                    cp.write_row(tuple(row[f] if row[f]!='' else None for f in FIELDS))
            cur.execute(f'DELETE FROM {TABLE}')
            cur.execute(f'INSERT INTO {TABLE} ({cols}) SELECT {cols} FROM bmkg_refresh_stage')
            cur.execute(f'SELECT COUNT(*) FROM {TABLE}')
            return cur.fetchone()[0]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--min-locations',type=int,default=200,
                        help='Minimum locations before replacing snapshot; validate coverage for deployment')
    parser.add_argument('--dry-run',action='store_true')
    args=parser.parse_args()
    if args.min_locations<1:
        parser.error('--min-locations must be >=1')
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent/'.env')
    load_dotenv(Path(__file__).resolve().parent.parent/'.env')
    load_dotenv(Path.cwd()/'.env')
    mongo_uri=os.getenv('MONGO_URI')
    pg_url=os.getenv('DATABASE_URL')
    if not mongo_uri or (not args.dry_run and not pg_url):
        parser.error('MONGO_URI required; DATABASE_URL also required unless --dry-run')
    import certifi
    from pymongo import MongoClient
    now=datetime.now(UTC)
    with MongoClient(mongo_uri,tlsCAFile=certifi.where(),serverSelectionTimeoutMS=15000) as client:
        client.admin.command('ping')
        cursor=client['teduh_raw']['bmkg_forecasts'].find({}).batch_size(250)
        try:
            rows,counts=select_current(cursor,now)
        finally:
            cursor.close()
    locations=len({r['adm4'] for r in rows})
    scopes=Counter(r['scope'] for r in rows)
    zones=Counter(r['location_timezone'] for r in rows)
    print(f'MongoDB docs scanned: {counts["documents"]:,}; candidates: {counts["candidate_rows"]:,}')
    print(f'Current nationwide forecast: {len(rows):,} rows across {locations:,} locations')
    print('Scopes:',dict(scopes),'Zones:',dict(zones))
    print('Skipped missing/unknown timezone locations:',counts['locations_missing_valid_timezone'])
    if locations<args.min_locations:
        raise SystemExit(f'ABORT: {locations} locations below minimum {args.min_locations}; PostgreSQL unchanged')
    if args.dry_run:
        print('Dry run complete; PostgreSQL unchanged')
        return
    import psycopg
    with psycopg.connect(pg_url,autocommit=True) as conn:
        n=publish(conn,rows)
    print(f'Refreshed {TABLE}: {n:,} rows')

if __name__=='__main__':
    main()
