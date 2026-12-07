"""TEDUH nationwide BMKG ETL.

Runs against the user's MongoDB Atlas collection, with no modification to the source.
Usage: python teduh_bmkg_full_etl.py [--limit 1000] [--output-dir outputs]
Prereqs: pip install pymongo python-dotenv certifi
Credentials: MONGO_URI in environment or .env beside script/current working directory.

Outputs: nationwide_bmkg_forecast_clean.csv, nationwide_bmkg_forecast_clean_report.json
Size is actual UTF-8 CSV file size, not MongoDB document size / SQL storage size.

TEDUH DATA HANDOFF REFERENCE (documentation only; this script processes BMKG)
File                                      | Contents / purpose
------------------------------------------|----------------------------------------------
nationwide_bmkg_forecast_clean.csv        | Nationwide 3-hourly forecast records; compare locations and time periods.
nationwide_bmkg_forecast_clean_report.json| BMKG ETL run counts and exported file-size evidence.
ridership_harmonized_audit.csv            | Jakarta daily ridership enriched with weather; preserves original values/flags.
weather_daily_location.csv                | Historical Open-Meteo daily weather by Jakarta-area location.
weather_daily_citywide.csv                | Historical citywide daily Open-Meteo summaries for ridership comparisons.

Note: Ridership totals are daily by reported mode/network, not station crowding or
public-vs-private travel-time comparisons. This list documents separate outputs;
this script does not generate the ridership or Open-Meteo files.

"""
import argparse
import csv
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

FIELDS = [
    "source_id", "adm1", "adm2", "adm3", "adm4", "province", "city", "district",
    "village", "latitude", "longitude", "location_timezone", "scope", "source",
    "analysis_date_raw", "analysis_date_utc", "retrieved_at_utc", "last_seen_at_utc",
    "valid_at_utc", "temperature_c", "precipitation_raw", "humidity_pct",
    "cloud_cover_pct", "wind_speed_raw", "wind_direction_deg", "wind_direction",
    "wind_direction_to", "visibility_raw", "visibility_text", "weather_code",
    "weather_description_id", "weather_description_en"
]


def utc_iso(value):
    if value is None or value == "":
        return ""
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return ""
    else:
        return ""
    if dt.tzinfo is None:
        # Do not invent timezone for a naive datetime.
        return ""
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def mongo_utc_iso(value):
    """Convert PyMongo BSON datetimes to UTC ISO 8601."""
    if not isinstance(value, datetime):
        return utc_iso(value)
    if value.tzinfo is None:
        # PyMongo BSON datetimes decode as naive UTC by default.
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def num(value, low=None, high=None):
    if value is None or value == "" or isinstance(value, bool):
        return ""
    try:
        x = float(value)
        if not (-float("inf") < x < float("inf")):
            return ""
        if (low is not None and x < low) or (high is not None and x > high):
            return ""
        return x
    except (TypeError, ValueError, OverflowError):
        return ""


def clean_text(value):
    return value.strip() if isinstance(value, str) else ("" if value is None else str(value))


def transformed_rows(doc, stats):
    payload = doc.get("payload") or {}
    if not isinstance(payload, dict):
        stats["invalid_payload_docs"] += 1
        return
    blocks = payload.get("data") or []
    if not isinstance(blocks, list):
        stats["invalid_payload_docs"] += 1
        return

    source_id = str(doc.get("_id", ""))
    seen = set()  # per-source-document duplication only; keep distinct forecast versions
    for block in blocks:
        if not isinstance(block, dict):
            stats["invalid_blocks"] += 1
            continue
        loc = block.get("lokasi") or payload.get("lokasi") or {}
        if not isinstance(loc, dict):
            stats["invalid_locations"] += 1
            continue
        adm4 = clean_text(loc.get("adm4") or doc.get("adm4"))
        groups = block.get("cuaca") or []
        if not isinstance(groups, list):
            stats["invalid_weather_groups"] += 1
            continue
        for group in groups:
            if not isinstance(group, list):
                stats["invalid_weather_groups"] += 1
                continue
            for w in group:
                stats["intervals_inspected"] += 1
                if not isinstance(w, dict):
                    stats["invalid_forecast_records"] += 1
                    continue
                valid_at = utc_iso(w.get("datetime"))
                if not adm4 or not valid_at:
                    stats["missing_keys"] += 1
                    continue
                key = (adm4, valid_at)
                if key in seen:
                    stats["duplicate_intervals_within_source"] += 1
                    continue
                seen.add(key)
                row = {
                    "source_id": source_id,
                    "adm1": clean_text(loc.get("adm1")),
                    "adm2": clean_text(loc.get("adm2")),
                    "adm3": clean_text(loc.get("adm3")),
                    "adm4": adm4,
                    "province": clean_text(loc.get("provinsi")),
                    "city": clean_text(loc.get("kotkab")),
                    "district": clean_text(loc.get("kecamatan")),
                    "village": clean_text(loc.get("desa")),
                    "latitude": num(loc.get("lat"), -90, 90),
                    "longitude": num(loc.get("lon"), -180, 180),
                    "location_timezone": clean_text(loc.get("timezone")),
                    "scope": clean_text(doc.get("scope")),
                    "source": clean_text(doc.get("source")),
                    "analysis_date_raw": clean_text(doc.get("analysis_date_raw")),
                    "analysis_date_utc": utc_iso(
                        clean_text(doc.get("analysis_date_raw")).replace("Z", "") + "+00:00"
                        if doc.get("analysis_date_raw") else None
                    ),
                    "retrieved_at_utc": mongo_utc_iso(doc.get("first_retrieved_at")),
                    "last_seen_at_utc": mongo_utc_iso(doc.get("last_seen_at")),
                    "valid_at_utc": valid_at,
                    "temperature_c": num(w.get("t"), -100, 70),
                    "precipitation_raw": num(w.get("tp"), 0),
                    "humidity_pct": num(w.get("hu"), 0, 100),
                    "cloud_cover_pct": num(w.get("tcc"), 0, 100),
                    "wind_speed_raw": num(w.get("ws"), 0),
                    "wind_direction_deg": num(w.get("wd_deg"), 0, 360),
                    "wind_direction": clean_text(w.get("wd")),
                    "wind_direction_to": clean_text(w.get("wd_to")),
                    "visibility_raw": num(w.get("vs"), 0),
                    "visibility_text": clean_text(w.get("vs_text")),
                    "weather_code": clean_text(w.get("weather")),
                    "weather_description_id": clean_text(w.get("weather_desc")),
                    "weather_description_en": clean_text(w.get("weather_desc_en")),
                }
                stats["rows_written"] += 1
                yield row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=0,
                        help="Pilot using at most N raw documents; omit for full ETL")
    parser.add_argument("--output-dir", default="outputs")
    parser.add_argument("--progress-every", type=int, default=10000)
    args = parser.parse_args()
    if args.limit < 0:
        parser.error("--limit must be nonnegative")

    try:
        import certifi
        from dotenv import load_dotenv
        from pymongo import MongoClient
    except ImportError:
        sys.exit("Install requirements: python -m pip install pymongo python-dotenv certifi")

    load_dotenv()
    uri = os.environ.get("MONGO_URI")
    if not uri:
        sys.exit("MONGO_URI not set. Place it in .env or environment (never commit credentials).")

    client = MongoClient(uri, tlsCAFile=certifi.where(), serverSelectionTimeoutMS=15000)
    client.admin.command("ping")
    coll = client["teduh_raw"]["bmkg_forecasts"]
    outdir = Path(args.output_dir)
    outdir.mkdir(parents=True, exist_ok=True)
    stem = "bmkg_clean_pilot" if args.limit else "nationwide_bmkg_forecast_clean"
    target = outdir / (stem + ".csv")
    partial = outdir / (stem + ".partial.csv")
    report_path = outdir / (stem + "_report.json")

    # NOTE: Collection may be changing via TTL or ongoing ingestion.
    # Record counts before and after; these are not guaranteed snapshot-isolated.
    count_start = coll.count_documents({})
    stats = Counter()
    start = datetime.now(timezone.utc)
    print(f"Starting ETL | source documents now: {count_start:,}", flush=True)
    print(f"Output: {target.resolve()}", flush=True)

    cursor = coll.find({}).batch_size(250)
    if args.limit:
        cursor = cursor.limit(args.limit)
    try:
        with partial.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            for doc in cursor:
                stats["documents_processed"] += 1
                prior = stats["rows_written"]
                for row in transformed_rows(doc, stats):
                    writer.writerow(row)
                if stats["rows_written"] == prior:
                    stats["documents_without_valid_intervals"] += 1
                if stats["documents_processed"] % args.progress_every == 0:
                    f.flush()
                    print(f"Processed {stats['documents_processed']:,} docs | "
                          f"{stats['rows_written']:,} rows | "
                          f"{partial.stat().st_size/1e9:.3f} GB", flush=True)
    finally:
        cursor.close()

    # Atomic rename only upon complete iteration; incomplete run retains .partial.csv.
    partial.replace(target)
    size_bytes = target.stat().st_size
    count_end = coll.count_documents({})
    stop = datetime.now(timezone.utc)
    report = {
        "dataset": "TEDUH cleaned nationwide BMKG forecasts",
        "source_collection": "teduh_raw.bmkg_forecasts",
        "run_type": "pilot" if args.limit else "full",
        "started_at_utc": start.isoformat(),
        "completed_at_utc": stop.isoformat(),
        "documents_in_collection_at_start": count_start,
        "documents_in_collection_at_end": count_end,
        "source_may_change_due_to_ttl": True,
        "metrics": dict(stats),
        "filename": str(target.resolve()),
        "output_utf8_csv_bytes": size_bytes,
        "output_GB_decimal": round(size_bytes / 1e9, 6),
        "output_GiB_binary": round(size_bytes / (1024**3), 6),
        "meets_1GB_uncompressed_CSV": size_bytes >= 1_000_000_000,
        "meets_1GiB_uncompressed_CSV": size_bytes >= 1024**3,
        "caveat": "Uncompressed UTF-8 CSV size, not PostgreSQL table size or compressed storage. Forecast measurement units and issue timestamp semantics require BMKG verification."
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\nFINISHED: ", target.resolve())
    print(f"Forecast rows: {stats['rows_written']:,}")
    print(f"Documents processed: {stats['documents_processed']:,}")
    print(f"Actual CSV: {size_bytes:,} bytes = {size_bytes/1e9:.4f} GB ({size_bytes/(1024**3):.4f} GiB)")
    print(f"At least 1.00 GB: {size_bytes >= 1e9}")
    print(f"At least 1.00 GiB: {size_bytes >= 1024**3}")
    print(f"Report: {report_path.resolve()}")
    print(f"Source count start/end: {count_start:,} / {count_end:,}")
    client.close()


if __name__ == "__main__":
    main()
