"""Run reproducible historical-data cleaning from Anne's existing MongoDB collections.

Usage from teduh-collector repo root:
    python etl/run_historical_etl.py --output-dir outputs/historical
Requires MONGO_URI in environment or .env; does not change MongoDB or PostgreSQL.
"""
import argparse
import json
import os
from pathlib import Path

from clean_openmeteo import transform_openmeteo
from clean_ridership import transform_ridership
from clean_nasa import transform_nasa


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', default='outputs/historical')
    parser.add_argument('--expected-locations', type=int, default=6)
    args = parser.parse_args()
    if args.expected_locations <= 0:
        parser.error('--expected-locations must be positive')

    import certifi
    from dotenv import load_dotenv
    from pymongo import MongoClient
    load_dotenv(Path.cwd() / '.env')
    load_dotenv(Path(__file__).resolve().parent / '.env')
    uri = os.environ.get('MONGO_URI')
    if not uri:
        parser.error('MONGO_URI missing (set it privately in environment or .env)')
    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    reports = {}
    with MongoClient(uri, tlsCAFile=certifi.where(), serverSelectionTimeoutMS=15000) as client:
        client.admin.command('ping')
        db = client['teduh_raw']
        hourly, loc, city, reports['openmeteo'] = transform_openmeteo(
            db['raw_open_meteo'].find(), expected_locations=args.expected_locations)
        hourly.to_csv(out / 'weather_hourly_clean.csv', index=False)
        loc.to_csv(out / 'weather_daily_location.csv', index=False)
        city.to_csv(out / 'weather_daily_citywide.csv', index=False)

        # Notebook uses find_one() for ridership. Preserve this choice for comparable output.
        doc = db['raw_ridership'].find_one({}, {'_id':0, 'payload.data':1})
        if not doc or not isinstance((doc.get('payload') or {}).get('data'), list):
            raise ValueError('No ridership payload.data list found')
        joined, audit, model = transform_ridership(doc['payload']['data'], city)
        joined.to_csv(out / 'ridership_joined_original_modes.csv', index=False)
        audit.to_csv(out / 'ridership_harmonized_audit.csv', index=False)
        model.to_csv(out / 'ridership_model_ready.csv', index=False)
        reports['ridership'] = {'source_documents_used':1, 'joined_rows':len(joined),
                                'harmonized_rows':len(audit),
                                'flagged_anomalies':int(audit['anomaly_flag'].sum()),
                                'imputed_rows':int(audit['was_imputed'].sum())}

        nasa, nasa_complete, reports['nasa'] = transform_nasa(
            db['raw_nasa_power'].find(), expected_locations=args.expected_locations)
        nasa.to_csv(out / 'nasa_daily_location.csv', index=False)
        nasa_complete.to_csv(out / 'nasa_daily_citywide_complete.csv', index=False)
    reports['notes'] = [
        'Historical weather and ridership are independent of live BMKG forecast sync.',
        'No holiday collection or holiday cleaning was present in the uploaded notebooks.',
        'Ridership reading follows notebook find_one() behavior; verify if multiple source documents exist.',
        'Weather daily completeness follows original notebook requirement of 24 valid hours per variable.',
        'Anomaly_flag is an audit flag, not a numeric adjustment.',
    ]
    (out / 'etl_report.json').write_text(json.dumps(reports, indent=2))
    print('Historical ETL completed. Outputs:', out.resolve())
    print(json.dumps(reports, indent=2))


if __name__ == '__main__':
    main()
