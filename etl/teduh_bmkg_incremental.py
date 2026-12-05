"""Export recently seen BMKG forecast versions as an incremental SQL-ready CSV.

This is the cleaning / handoff layer only. It NEVER calls BMKG's API, modifies
MongoDB documents, loads PostgreSQL, or changes your full cleaned export.

Examples:
    python teduh_bmkg_incremental.py
    python teduh_bmkg_incremental.py --lookback-hours 72
    python teduh_bmkg_incremental.py --since 2026-12-05T00:00:00Z

For reliable automated sync: schedule this script after the existing collector,
and have PostgreSQL UPSERT using (adm4, analysis_date_utc, valid_at_utc).
The default 48h overlap intentionally repeats some rows; SQL UPSERT makes it safe.
"""
import argparse
import csv
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from teduh_bmkg_full_etl import FIELDS, transformed_rows

UTC = timezone.utc


def parse_utc(text):
    try:
        dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except (ValueError, AttributeError) as exc:
        raise ValueError("--since must be an ISO-8601 timestamp with timezone, e.g. 2026-12-05T00:00:00Z") from exc
    if dt.tzinfo is None:
        raise ValueError("--since needs an explicit UTC offset or Z")
    return dt.astimezone(UTC)


def run_incremental(coll, output_dir, since, until, max_documents=0, progress_every=5000):
    """Read source MongoDB documents seen in a time window, write cleaned delta.

    Returns a report dictionary. Atomic writes: CSV and report are committed only
    when the scan finishes. No persistent checkpoint is advanced by this script;
    rerun overlapping windows and use idempotent SQL upserts instead.
    """
    if since >= until:
        raise ValueError("Start of window must be before end")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    suffix = f"{since:%Y%m%dT%H%M%SZ}_{until:%Y%m%dT%H%M%SZ}"
    csv_path = out / f"bmkg_incremental_{suffix}.csv"
    partial_path = out / f"bmkg_incremental_{suffix}.partial.csv"
    report_path = out / f"bmkg_incremental_{suffix}_report.json"
    if csv_path.exists() or partial_path.exists():
        raise FileExistsError(f"Output already exists for this time window: {csv_path}; use a new window or move the existing file")

    # Collector updates last_seen_at on both new and revisited forecasts.
    # A fixed until bound avoids changing results as the scan runs.
    query = {"last_seen_at": {"$gte": since, "$lt": until}}
    stats = Counter()
    began = datetime.now(UTC)
    cursor = coll.find(query).batch_size(200)
    if max_documents:
        cursor = cursor.limit(max_documents)
    try:
        with partial_path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDS)
            writer.writeheader()
            for doc in cursor:
                stats["documents_processed"] += 1
                prev = stats["rows_written"]
                for row in transformed_rows(doc, stats):
                    writer.writerow(row)
                if stats["rows_written"] == prev:
                    stats["documents_without_valid_intervals"] += 1
                if progress_every and stats["documents_processed"] % progress_every == 0:
                    print(f"Processed {stats['documents_processed']:,} source documents; {stats['rows_written']:,} cleaned rows", flush=True)
    except BaseException:
        # Keep partial for diagnosis, never publish it as a complete delta.
        raise
    finally:
        cursor.close()

    partial_path.replace(csv_path)
    report = {
        "dataset": "TEDUH incremental cleaned BMKG forecasts",
        "source_collection": "teduh_raw.bmkg_forecasts",
        "filter_field": "last_seen_at",
        "window_since_inclusive_utc": since.isoformat(),
        "window_until_exclusive_utc": until.isoformat(),
        "run_started_at_utc": began.isoformat(),
        "run_completed_at_utc": datetime.now(UTC).isoformat(),
        "metrics": dict(stats),
        "csv_filename": csv_path.name,
        "csv_bytes": csv_path.stat().st_size,
        "postgres_upsert_key": ["adm4", "analysis_date_utc", "valid_at_utc"],
        "important_notes": [
            "Not an API collector; the source collector must have already fetched new forecasts into MongoDB.",
            "Overlapping windows intentionally contain repeated forecast versions; downstream PostgreSQL must UPSERT, not append blindly.",
            "Only forecast versions still present in MongoDB can be exported; national documents may expire after 14 days.",
            "This is not a guarantee that each nationwide location has an up-to-date forecast; collection uses a rolling sweep.",
            "Forecast weather measurement semantics (including tp) must be interpreted using BMKG definitions.",
        ],
    }
    # JSON report is written atomically too.
    tmp_report = report_path.with_suffix(".partial.json")
    tmp_report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    tmp_report.replace(report_path)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--since", help="UTC ISO-8601 start; default: current time minus lookback hours")
    parser.add_argument("--lookback-hours", type=float, default=48, help="Default 48h overlap, when --since is omitted")
    parser.add_argument("--output-dir", default="outputs/incremental")
    parser.add_argument("--limit", type=int, default=0, help="Pilot test, max source documents; not for production sync")
    args = parser.parse_args()
    if args.lookback_hours <= 0 or args.limit < 0:
        parser.error("--lookback-hours must be positive and --limit nonnegative")
    until = datetime.now(UTC)
    since = parse_utc(args.since) if args.since else until - timedelta(hours=args.lookback_hours)
    if since >= until:
        parser.error("--since must be in the past")
    try:
        from dotenv import load_dotenv
        from pymongo import MongoClient
        import certifi
    except ImportError:
        sys.exit("Install: python -m pip install pymongo python-dotenv certifi")
    load_dotenv(dotenv_path=Path(__file__).resolve().parent / ".env")
    load_dotenv(dotenv_path=Path.cwd() / ".env")
    uri = os.environ.get("MONGO_URI")
    if not uri:
        sys.exit("MONGO_URI missing. Set it in your environment or local .env. Never commit secrets.")
    client = MongoClient(uri, tlsCAFile=certifi.where(), serverSelectionTimeoutMS=15000)
    try:
        client.admin.command("ping")
        coll = client["teduh_raw"]["bmkg_forecasts"]
        report = run_incremental(coll, args.output_dir, since, until, args.limit)
    finally:
        client.close()
    print("DONE", report["csv_filename"], f"{report['metrics'].get('rows_written', 0):,} rows")
    print("SQL handoff key: adm4 + analysis_date_utc + valid_at_utc")


if __name__ == "__main__":
    main()
