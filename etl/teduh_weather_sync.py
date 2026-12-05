"""TEDUH: refresh current Jakarta BMKG forecasts from Anne's MongoDB into PostgreSQL.

Run after Anne's Jakarta collection finishes:
    python etl/teduh_weather_sync.py --dry-run
    python etl/teduh_weather_sync.py

No BMKG API calls, full-history export, incremental lookback CSV, or local data files.
Reads MongoDB teduh_raw.bmkg_forecasts, cleans today's/tomorrow's forecast
periods (Asia/Jakarta), keeps newest issue per location/forecast time, and
atomically replaces an independent PostgreSQL current-forecast table.

Requires MONGO_URI and DATABASE_URL as environment variables or in a local .env.
Mita should confirm public.bmkg_current_forecasts is an approved destination.
"""
import argparse
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

UTC = timezone.utc
JKT = ZoneInfo("Asia/Jakarta")
TABLE = "public.bmkg_current_forecasts"
FIELDS = [
    "source_id", "adm1", "adm2", "adm3", "adm4", "province", "city", "district",
    "village", "latitude", "longitude", "location_timezone", "scope", "source",
    "analysis_date_raw", "analysis_date_utc", "retrieved_at_utc", "last_seen_at_utc",
    "valid_at_utc", "temperature_c", "precipitation_raw", "humidity_pct",
    "cloud_cover_pct", "wind_speed_raw", "wind_direction_deg", "wind_direction",
    "wind_direction_to", "visibility_raw", "visibility_text", "weather_code",
    "weather_description_id", "weather_description_en",
]
TIMES = {"analysis_date_utc", "retrieved_at_utc", "last_seen_at_utc", "valid_at_utc"}
NUMBERS = {"latitude", "longitude", "temperature_c", "precipitation_raw", "humidity_pct",
           "cloud_cover_pct", "wind_speed_raw", "wind_direction_deg"}


def iso_utc(value, bson=False):
    """PyMongo decodes BSON datetimes as naive UTC; BMKG strings need timezone."""
    if value is None or value == "":
        return ""
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00")) if isinstance(value, str) else value
        if not isinstance(dt, datetime):
            return ""
        if dt.tzinfo is None:
            if not bson:
                return ""
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    except ValueError:
        return ""


def txt(value):
    return value.strip() if isinstance(value, str) else ("" if value is None else str(value))


def number(value, minimum=None, maximum=None):
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        v = float(value)
        if not (-float("inf") < v < float("inf")):
            return None
        if minimum is not None and v < minimum:
            return None
        if maximum is not None and v > maximum:
            return None
        return v
    except (ValueError, TypeError, OverflowError):
        return None


def local_window(now_utc):
    """UTC boundaries for both Jakarta calendar days: today and tomorrow."""
    today = now_utc.astimezone(JKT).date()
    start = datetime.combine(today, datetime.min.time(), tzinfo=JKT)
    end = start + timedelta(days=2)
    return start.astimezone(UTC), end.astimezone(UTC)


def clean_doc(doc, start, end, counts):
    issue = iso_utc(doc.get("analysis_date"), bson=True) or iso_utc(doc.get("analysis_date_raw"))
    if not issue:
        counts["missing_issue_time"] += 1
        return
    payload = doc.get("payload") or {}
    if not isinstance(payload, dict):
        counts["invalid_payloads"] += 1
        return
    blocks = payload.get("data") or []
    if not isinstance(blocks, list):
        counts["invalid_payloads"] += 1
        return
    last_seen = iso_utc(doc.get("last_seen_at"), bson=True)
    first_seen = iso_utc(doc.get("first_retrieved_at"), bson=True)
    unique = set()
    for block in blocks:
        if not isinstance(block, dict):
            continue
        loc = block.get("lokasi") or payload.get("lokasi") or {}
        if not isinstance(loc, dict):
            continue
        adm4 = txt(loc.get("adm4") or doc.get("adm4"))
        if not adm4.startswith("31."):
            continue
        groups = block.get("cuaca") or []
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, list):
                continue
            for slot in group:
                if not isinstance(slot, dict):
                    continue
                valid = iso_utc(slot.get("datetime"))
                if not valid:
                    counts["bad_valid_times"] += 1
                    continue
                when = datetime.fromisoformat(valid.replace("Z", "+00:00"))
                if not (start <= when < end):
                    continue
                key = adm4, valid
                if key in unique:
                    continue
                unique.add(key)
                yield {
                    "source_id": str(doc.get("_id", "")),
                    "adm1": txt(loc.get("adm1")), "adm2": txt(loc.get("adm2")),
                    "adm3": txt(loc.get("adm3")), "adm4": adm4,
                    "province": txt(loc.get("provinsi")), "city": txt(loc.get("kotkab")),
                    "district": txt(loc.get("kecamatan")), "village": txt(loc.get("desa")),
                    "latitude": number(loc.get("lat"), -90, 90),
                    "longitude": number(loc.get("lon"), -180, 180),
                    "location_timezone": txt(loc.get("timezone")) or "Asia/Jakarta",
                    "scope": txt(doc.get("scope")), "source": txt(doc.get("source")) or "BMKG",
                    "analysis_date_raw": txt(doc.get("analysis_date_raw")),
                    "analysis_date_utc": issue, "retrieved_at_utc": first_seen,
                    "last_seen_at_utc": last_seen, "valid_at_utc": valid,
                    "temperature_c": number(slot.get("t"), -100, 70),
                    "precipitation_raw": number(slot.get("tp"), 0),
                    "humidity_pct": number(slot.get("hu"), 0, 100),
                    "cloud_cover_pct": number(slot.get("tcc"), 0, 100),
                    "wind_speed_raw": number(slot.get("ws"), 0),
                    "wind_direction_deg": number(slot.get("wd_deg"), 0, 360),
                    "wind_direction": txt(slot.get("wd")),
                    "wind_direction_to": txt(slot.get("wd_to")),
                    "visibility_raw": number(slot.get("vs"), 0),
                    "visibility_text": txt(slot.get("vs_text")),
                    "weather_code": txt(slot.get("weather")),
                    "weather_description_id": txt(slot.get("weather_desc")),
                    "weather_description_en": txt(slot.get("weather_desc_en")),
                }


def select_current(docs, now_utc):
    start, end = local_window(now_utc)
    counts = Counter()
    winners = {}
    for doc in docs:
        counts["documents"] += 1
        for row in clean_doc(doc, start, end, counts):
            counts["candidate_rows"] += 1
            key = row["adm4"], row["valid_at_utc"]
            rank = row["analysis_date_utc"], row["last_seen_at_utc"]
            prior = winners.get(key)
            if prior is None or rank > (prior["analysis_date_utc"], prior["last_seen_at_utc"]):
                winners[key] = row
    return list(winners.values()), counts


def pg_type(name):
    if name in TIMES:
        return "TIMESTAMPTZ"
    if name in NUMBERS:
        return "DOUBLE PRECISION"
    return "TEXT"


def create_sql():
    cols = ",\n".join(f'"{name}" {pg_type(name)}' +
                      (" NOT NULL" if name in {"adm4", "valid_at_utc"} else "")
                      for name in FIELDS)
    return f"CREATE TABLE IF NOT EXISTS {TABLE} (\n{cols},\nPRIMARY KEY (adm4, valid_at_utc)\n)"


def publish(conn, rows):
    """Refresh in one transaction; failed refresh retains previously published table."""
    cols = ", ".join(f'"{name}"' for name in FIELDS)
    with conn.transaction():
        with conn.cursor() as cur:
            cur.execute(create_sql())
            cur.execute(f"CREATE TEMP TABLE bmkg_refresh_stage (LIKE {TABLE}) ON COMMIT DROP")
            with cur.copy(f"COPY bmkg_refresh_stage ({cols}) FROM STDIN") as cp:
                for row in rows:
                    cp.write_row(tuple(row[name] if row[name] != "" else None for name in FIELDS))
            cur.execute(f"DELETE FROM {TABLE}")
            cur.execute(f"INSERT INTO {TABLE} ({cols}) SELECT {cols} FROM bmkg_refresh_stage")
            cur.execute(f"SELECT COUNT(*) FROM {TABLE}")
            return cur.fetchone()[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-age-hours", type=float, default=36,
                        help="Use only source records seen in the preceding N hours")
    parser.add_argument("--min-locations", type=int, default=200,
                        help="Safety guard: do not replace existing table below this count")
    parser.add_argument("--dry-run", action="store_true", help="Read/clean MongoDB without modifying PostgreSQL")
    args = parser.parse_args()
    if args.max_age_hours <= 0 or args.min_locations < 1:
        parser.error("max-age-hours must be >0 and min-locations must be >=1")

    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
    load_dotenv(Path.cwd() / ".env")
    mongo_uri = os.getenv("MONGO_URI")
    pg_url = os.getenv("DATABASE_URL")
    if not mongo_uri or (not args.dry_run and not pg_url):
        parser.error("MONGO_URI required; DATABASE_URL also required unless --dry-run")

    from pymongo import MongoClient
    import certifi
    now = datetime.now(UTC)
    cutoff = now - timedelta(hours=args.max_age_hours)
    with MongoClient(mongo_uri, tlsCAFile=certifi.where(), serverSelectionTimeoutMS=15000) as client:
        client.admin.command("ping")
        docs = client["teduh_raw"]["bmkg_forecasts"].find({
            "adm4": {"$regex": r"^31\."}, "last_seen_at": {"$gte": cutoff}
        }).batch_size(250)
        try:
            rows, counts = select_current(docs, now)
        finally:
            docs.close()

    locations = len({row["adm4"] for row in rows})
    print(f"Read {counts['documents']:,} MongoDB documents; selected {len(rows):,} "
          f"forecast rows for {locations:,} Jakarta locations.")
    if locations < args.min_locations:
        raise SystemExit(f"ABORT: only {locations} locations; refusing to replace PostgreSQL. "
                         "Check collector completion/freshness before retrying.")
    if args.dry_run:
        print("Dry run complete; no PostgreSQL changes.")
        return

    import psycopg
    # autocommit=True avoids implicit transactions before refresh(); refresh() itself
    # explicitly encloses the CREATE/STAGE/DELETE/INSERT in one transaction.
    with psycopg.connect(pg_url, autocommit=True) as conn:
        count = publish(conn, rows)
    print(f"Updated {TABLE}: {count:,} forecast rows.")


if __name__ == "__main__":
    main()
