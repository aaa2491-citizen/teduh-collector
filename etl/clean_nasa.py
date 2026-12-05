"""Clean NASA POWER historical data stored in teduh_raw.raw_nasa_power.
Based on 02_validate_nasa.ipynb. This is historical validation, not a live forecast.
"""
import numpy as np
import pandas as pd

RENAME = {'PRECTOTCORR':'rainfall_mm', 'T2M':'temperature_c',
          'T2M_MAX':'temperature_max_c', 'T2M_MIN':'temperature_min_c',
          'RH2M':'humidity_pct'}


def transform_nasa(documents, expected_locations=6):
    frames = []
    for doc in documents:
        parameters = ((doc.get('payload') or {}).get('properties') or {}).get('parameter')
        if not isinstance(parameters, dict) or not parameters:
            continue
        frame = pd.DataFrame(parameters).rename_axis('date').reset_index()
        frame['location'] = doc.get('point_name')
        frame['latitude'] = doc.get('lat')
        frame['longitude'] = doc.get('lon')
        frame = frame.replace(doc.get('fill_value', -999), np.nan)
        frames.append(frame)
    if not frames:
        raise ValueError('No usable NASA POWER documents')
    all_data = pd.concat(frames, ignore_index=True).rename(columns=RENAME)
    all_data['date'] = pd.to_datetime(all_data['date'], format='%Y%m%d', errors='coerce')
    for name in RENAME.values():
        if name in all_data:
            all_data[name] = pd.to_numeric(all_data[name], errors='coerce')
    all_data = all_data.dropna(subset=['date', 'location'])
    duplicates = int(all_data.duplicated(['location', 'date']).sum())
    all_data = all_data.drop_duplicates(['location', 'date'], keep='last')
    # Notebook validates min/mean/max discrepancies; report rather than silently alter.
    invalid_temp = int(((all_data['temperature_min_c'] > all_data['temperature_max_c']) |
                        (all_data['temperature_c'] < all_data['temperature_min_c']) |
                        (all_data['temperature_c'] > all_data['temperature_max_c'])).sum())
    daily = all_data.groupby('date', as_index=False).agg(
        rainfall_mm=('rainfall_mm', 'mean'),
        temperature_c=('temperature_c', 'mean'),
        humidity_pct=('humidity_pct', 'mean'),
        locations_rainfall=('rainfall_mm', 'count'),
        locations_temperature=('temperature_c', 'count'))
    complete = daily.loc[(daily['locations_rainfall'] == expected_locations) &
                         (daily['locations_temperature'] == expected_locations)].copy()
    return all_data, complete, {'duplicate_location_dates':duplicates,
                                'invalid_temperature_records':invalid_temp}
