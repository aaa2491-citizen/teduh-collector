"""TEDUH BMKG: idempotent CSV -> PostgreSQL import.

Initial import:
    python teduh_postgres_sync.py --csv outputs/nationwide_bmkg_forecast_clean.csv
Incremental import:
    python teduh_postgres_sync.py --csv outputs/incremental/bmkg_incremental_*.csv

Requires DATABASE_URL pointing to Mita's PostgreSQL (psycopg 3 connection string).
Uses transactionally committed batches. Safe to rerun overlapping CSVs.
Does NOT read or change MongoDB, call BMKG or schedule jobs.
"""
import argparse
import csv
import io
import os
from pathlib import Path

from teduh_bmkg_full_etl import FIELDS

KEY = ("adm4", "analysis_date_utc", "valid_at_utc")
TIMES = {"analysis_date_utc", "retrieved_at_utc", "last_seen_at_utc", "valid_at_utc"}
NUMBERS = {"latitude", "longitude", "temperature_c", "precipitation_raw", "humidity_pct", "cloud_cover_pct", "wind_speed_raw", "wind_direction_deg"}


def typed_column(name):
    if name in TIMES:
        return "TIMESTAMPTZ"
    if name in NUMBERS:
        return "DOUBLE PRECISION"
    return "TEXT"


def schema_sql():
    columns = ",\n".join(f'"{name}" {typed_column(name)}' + (" NOT NULL" if name in KEY else "") for name in FIELDS)
    return f'''CREATE TABLE IF NOT EXISTS public.bmkg_forecasts_clean (
{columns},
PRIMARY KEY (adm4, analysis_date_utc, valid_at_utc)
);
CREATE INDEX IF NOT EXISTS bmkg_lookup_idx
    ON public.bmkg_forecasts_clean (adm4, valid_at_utc, analysis_date_utc DESC);'''


def merge_sql():
    columns = ", ".join(f'"{c}"' for c in FIELDS)
    selects = []
    for col in FIELDS:
        src = f'NULLIF(s."{col}", \'\')'
        if col in TIMES or col in NUMBERS:
            src = f'{src}::{typed_column(col)}'
        selects.append(f'{src} AS "{col}"')
    chosen = ", ".join(f'"{c}"' for c in KEY)
    # Dedup within one batch; select the latest observed copy of a forecast version.
    # A null last_seen_at is allowed but receives lower precedence.
    updates = []
    for col in FIELDS:
        if col in KEY:
            continue
        # A newer incoming retrieval should not overwrite a fresher existing version.
        updates.append(f'"{col}" = EXCLUDED."{col}"')
    assignments = ",\n".join(updates)
    return f'''INSERT INTO public.bmkg_forecasts_clean ({columns})
SELECT {columns} FROM (
    SELECT DISTINCT ON ({chosen}) {columns}
    FROM (
        SELECT {", ".join(selects)} FROM pg_temp.bmkg_stage AS s
    ) AS parsed
    WHERE adm4 IS NOT NULL AND analysis_date_utc IS NOT NULL AND valid_at_utc IS NOT NULL
    ORDER BY {chosen}, last_seen_at_utc DESC NULLS LAST
) AS latest
ON CONFLICT (adm4, analysis_date_utc, valid_at_utc) DO UPDATE SET
{assignments}
WHERE public.bmkg_forecasts_clean.last_seen_at_utc IS NULL
   OR (EXCLUDED.last_seen_at_utc IS NOT NULL
       AND EXCLUDED.last_seen_at_utc >= public.bmkg_forecasts_clean.last_seen_at_utc);'''


def batches(reader, count):
    group = []
    for row in reader:
        group.append(row)
        if len(group) == count:
            yield group
            group = []
    if group:
        yield group


def load_file(conn, filename, batch_size=10000):
    path = Path(filename)
    total = 0
    with path.open("r", encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source)
        if reader.fieldnames is None or set(reader.fieldnames) != set(FIELDS):
            raise ValueError(f"Unexpected CSV header in {filename}; expected exactly the ETL field names")
        for batch in batches(reader, batch_size):
            # Each COPY and merge run inside one transaction. Failed batches roll back.
            with conn.transaction():
                with conn.cursor() as cur:
                    cur.execute("TRUNCATE pg_temp.bmkg_stage")
                    with cur.copy("COPY pg_temp.bmkg_stage FROM STDIN WITH (FORMAT CSV, NULL '')") as cp:
                        buffer = io.StringIO(newline="")
                        writer = csv.writer(buffer, lineterminator="\n")
                        for row in batch:
                            writer.writerow([row.get(k, "") for k in FIELDS])
                        cp.write(buffer.getvalue().encode("utf-8"))
                    cur.execute(merge_sql())
                    merged = cur.rowcount
            total += len(batch)
            if total % 100000 < batch_size or total == len(batch):
                print(f"  {path.name}: {total:,} input rows processed (last batch upserts: {merged:,})", flush=True)
    print(f"DONE {path.name}: {total:,} input rows, idempotent merge complete")
    return total


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--csv", nargs="+", required=True, help="One or more CSV files or wildcard-expanded paths")
    p.add_argument("--batch-size", type=int, default=10000)
    args = p.parse_args()
    if args.batch_size < 1:
        p.error("batch-size must be positive")
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
    load_dotenv(Path.cwd() / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        p.error("DATABASE_URL missing; ask Mita for an authorized PostgreSQL connection string")
    import psycopg
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(schema_sql())
        conn.execute("CREATE TEMP TABLE bmkg_stage (" + ", ".join(f'"{f}" TEXT' for f in FIELDS) + ") ON COMMIT PRESERVE ROWS")
        for file in args.csv:
            load_file(conn, file, args.batch_size)
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM public.bmkg_forecasts_clean")
            print("PostgreSQL total cleaned forecast versions:", f"{cur.fetchone()[0]:,}")


if __name__ == "__main__":
    main()
