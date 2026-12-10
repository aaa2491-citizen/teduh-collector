"""Print every number for the cleaning slide. Read-only: changes nothing in MongoDB or PostgreSQL.

Run from the etl folder (same place as run_historical_etl.py):
    python run_cleaning_report.py

Needs MONGO_URI in .env, like run_historical_etl.py. Loads the data exactly the way
run_historical_etl.py does, then calls cleaning_report() on it. BMKG numbers come from the
report the full BMKG ETL already wrote (outputs/nationwide_bmkg_forecast_clean_report.json),
so the 1.4 GB clean is not rerun.
"""
import json
import os
from pathlib import Path

import certifi
from dotenv import load_dotenv
from pymongo import MongoClient

from cleaning_report import cleaning_report

HERE = Path(__file__).resolve().parent
BMKG_REPORT_CANDIDATES = [
    HERE / "outputs" / "nationwide_bmkg_forecast_clean_report.json",
    HERE.parent / "outputs" / "nationwide_bmkg_forecast_clean_report.json",
    Path.cwd() / "outputs" / "nationwide_bmkg_forecast_clean_report.json",
]


def bmkg_section():
    print("\n=== BMKG nationwide forecasts (from the full ETL's own report) ===")
    path = next((p for p in BMKG_REPORT_CANDIDATES if p.exists()), None)
    if path is None:
        print("Report not found. Run once: python teduh_bmkg_full_etl.py --output-dir outputs")
        return None
    report = json.loads(path.read_text(encoding="utf-8"))
    m = report.get("metrics", {})
    rows = {
        "report_file": str(path),
        "run_type": report.get("run_type"),
        "completed_at_utc": report.get("completed_at_utc"),
        "documents_processed": m.get("documents_processed"),
        "intervals_inspected": m.get("intervals_inspected"),
        "missing_keys_dropped": m.get("missing_keys", 0),
        "duplicate_intervals_within_source": m.get("duplicate_intervals_within_source", 0),
        "invalid_records_or_payloads": sum(m.get(k, 0) for k in (
            "invalid_payload_docs", "invalid_blocks", "invalid_locations",
            "invalid_weather_groups", "invalid_forecast_records")),
        "documents_without_valid_intervals": m.get("documents_without_valid_intervals", 0),
        "clean_rows_written": m.get("rows_written"),
        "output_GB_decimal": report.get("output_GB_decimal"),
    }
    for k, v in rows.items():
        print(f"{k:36} {v}")
    return rows


def main():
    load_dotenv(Path.cwd() / ".env")
    load_dotenv(HERE / ".env")
    uri = os.environ.get("MONGO_URI")
    if not uri:
        raise SystemExit("MONGO_URI missing: add it to .env (never paste it in chat)")

    with MongoClient(uri, tlsCAFile=certifi.where(), serverSelectionTimeoutMS=15000) as client:
        client.admin.command("ping")
        db = client["teduh_raw"]
        om_docs = list(db["raw_open_meteo"].find())
        nasa_docs = list(db["raw_nasa_power"].find())
        # Same as run_historical_etl.py: the ridership list lives in payload.data of one document.
        ridership_docs = db["raw_ridership"].count_documents({})
        doc = db["raw_ridership"].find_one({}, {"_id": 0, "payload.data": 1})
        if not doc or not isinstance((doc.get("payload") or {}).get("data"), list):
            raise SystemExit("No ridership payload.data list found")
        print(f"raw_ridership documents in MongoDB: {ridership_docs}"
              "  (if > 1, find_one() reads only one of them; check it is the newest)")
        cleaning_report(om_docs, nasa_docs, doc["payload"]["data"])
    bmkg_section()


if __name__ == "__main__":
    main()
