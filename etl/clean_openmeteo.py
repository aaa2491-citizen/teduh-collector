"""Transform existing MongoDB teduh_raw.raw_open_meteo documents into daily weather.
Extracted from 01_explore_data.ipynb. Does not call Open-Meteo's API.
"""
import pandas as pd

RENAME = {
    'precipitation_previous_day1': 'rainfall_mm',
    'temperature_2m_previous_day1': 'temperature_c',
    'relative_humidity_2m_previous_day1': 'humidity_pct',
}


def transform_openmeteo(documents, expected_locations=6):
    frames = []
    for doc in documents:
        hourly = (doc.get('payload') or {}).get('hourly')
        if not isinstance(hourly, dict) or 'time' not in hourly:
            continue
        frame = pd.DataFrame(hourly)
        frame['location'] = doc.get('point_name')
        frame['latitude'] = doc.get('lat')
        frame['longitude'] = doc.get('lon')
        frames.append(frame)
    if not frames:
        raise ValueError('No valid hourly Open-Meteo data in MongoDB')
    hourly = pd.concat(frames, ignore_index=True).rename(columns=RENAME)
    for field in ['rainfall_mm', 'temperature_c', 'humidity_pct']:
        if field not in hourly:
            raise ValueError(f'Missing Open-Meteo field: {field}')
        hourly[field] = pd.to_numeric(hourly[field], errors='coerce')
    hourly['time'] = pd.to_datetime(hourly['time'], errors='coerce')
    hourly = hourly.dropna(subset=['time', 'location'])
    # Prevent identical snapshots from artificially increasing coverage.
    duplicates = int(hourly.duplicated(['location', 'time']).sum())
    hourly = hourly.drop_duplicates(['location', 'time'], keep='last').copy()
    hourly['date'] = hourly['time'].dt.normalize()

    location = hourly.groupby(['location', 'date'], as_index=False).agg(
        rainfall_mm=('rainfall_mm', lambda x: x.sum(min_count=24)),
        temperature_c=('temperature_c', lambda x: x.mean() if x.count() == 24 else float('nan')),
        humidity_pct=('humidity_pct', lambda x: x.mean() if x.count() == 24 else float('nan')),
        rainfall_hours=('rainfall_mm', 'count'),
        temperature_hours=('temperature_c', 'count'),
        humidity_hours=('humidity_pct', 'count'),
    )
    citywide = location.groupby('date', as_index=False).agg(
        rainfall_mm=('rainfall_mm', 'mean'),
        temperature_c=('temperature_c', 'mean'),
        humidity_pct=('humidity_pct', 'mean'),
        locations_rainfall=('rainfall_mm', 'count'),
        locations_temperature=('temperature_c', 'count'),
        locations_humidity=('humidity_pct', 'count'),
    )
    complete = citywide.loc[
        (citywide['locations_rainfall'] == expected_locations) &
        (citywide['locations_temperature'] == expected_locations)
    ].copy()
    return hourly, location, complete, {'duplicate_location_hours': duplicates}
