"""One command: recent MongoDB BMKG docs -> cleaned incremental CSV -> PostgreSQL.

    python teduh_bmkg_sync.py --lookback-hours 48

Run on a scheduler AFTER collector; repeatable because SQL uses idempotent upserts.
The incremental CSV is retained for audit/debugging. Do not commit it to Git.
"""
import argparse
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from teduh_bmkg_incremental import run_incremental, parse_utc
from teduh_postgres_sync import schema_sql, load_file, FIELDS


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lookback-hours', type=float, default=48)
    parser.add_argument('--since', help='optional ISO UTC timestamp to backfill from')
    parser.add_argument('--output-dir', default='outputs/incremental')
    parser.add_argument('--batch-size', type=int, default=10000)
    args = parser.parse_args()
    if args.lookback_hours <= 0 or args.batch_size <= 0:
        parser.error('lookback-hours and batch-size must be positive')

    from dotenv import load_dotenv
    import certifi
    from pymongo import MongoClient
    import psycopg

    load_dotenv(Path(__file__).resolve().parent / '.env')
    load_dotenv(Path.cwd() / '.env')
    uri = os.getenv('MONGO_URI')
    pg = os.getenv('DATABASE_URL')
    if not uri or not pg:
        parser.error('MONGO_URI and DATABASE_URL required; never paste credentials into code or chat')
    until = datetime.now(timezone.utc)
    since = parse_utc(args.since) if args.since else until - timedelta(hours=args.lookback_hours)
    with MongoClient(uri, tlsCAFile=certifi.where(), serverSelectionTimeoutMS=15000) as mongo:
        mongo.admin.command('ping')
        report = run_incremental(mongo['teduh_raw']['bmkg_forecasts'], args.output_dir, since, until)

    incremental_path = Path(args.output_dir) / report['csv_filename']
    with psycopg.connect(pg, autocommit=True) as conn:
        conn.execute(schema_sql())
        conn.execute('CREATE TEMP TABLE bmkg_stage (' + ', '.join(f'"{f}" TEXT' for f in FIELDS) + ') ON COMMIT PRESERVE ROWS')
        load_file(conn, incremental_path, args.batch_size)
    print('SYNC COMPLETE — MongoDB → cleaned CSV → PostgreSQL')


if __name__ == '__main__':
    main()
