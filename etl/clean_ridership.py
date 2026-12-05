"""Clean Jakarta ridership and join complete daily Open-Meteo weather.
Based on 01_explore_data.ipynb. Original reported values are preserved for audit.
"""
import pandas as pd

RENAME = {
    'periode_data': 'period', 'tanggal': 'date',
    'jenis_moda': 'transport_mode',
    'jumlah_penumpang_per_hari': 'daily_passengers',
}


def transform_ridership(raw_records, weather_city):
    df = pd.DataFrame(raw_records).rename(columns=RENAME)
    necessary = ['date', 'transport_mode', 'daily_passengers']
    missing = [x for x in necessary if x not in df]
    if missing:
        raise ValueError(f'Missing ridership columns: {missing}')
    df['transport_mode'] = df['transport_mode'].astype('string').str.strip().str.lower()
    df['daily_passengers'] = pd.to_numeric(
        df['daily_passengers'].astype('string').str.replace(',', '', regex=False), errors='coerce')
    df['date'] = pd.to_datetime(df['date'], format='%Y-%m-%d', errors='coerce')
    df = df.dropna(subset=['date', 'transport_mode']).copy()
    df['day_of_week'] = df['date'].dt.dayofweek
    df['month'] = df['date'].dt.month
    df['is_weekend'] = df['day_of_week'] >= 5

    # Original notebook joins on date (many-to-one), dropping unmatched dates.
    joined = df.merge(weather_city[['date', 'rainfall_mm', 'temperature_c']],
                      on='date', how='inner', validate='many_to_one')
    harmonized = joined.copy()
    harmonized['transport_mode'] = harmonized['transport_mode'].replace({
        'transjakarta': 'transjakarta_network', 'mikrotrans': 'transjakarta_network'})
    # Original notebook sums modes after merging. Preserve original reported amounts.
    harmonized = harmonized.groupby(['date', 'transport_mode'], as_index=False).agg(
        daily_passengers=('daily_passengers', 'sum'),
        rainfall_mm=('rainfall_mm', 'first'),
        temperature_c=('temperature_c', 'first'))
    harmonized['passengers_original'] = harmonized['daily_passengers'].copy()
    harmonized['daily_passengers'] = harmonized['daily_passengers'].astype(float)
    harmonized['was_adjusted'] = False  # Notebook flags anomalies; it does NOT apply a doubling correction.
    harmonized['anomaly_flag'] = (
        harmonized['transport_mode'].isin(['krl', 'kci commuter bandara']) &
        harmonized['date'].between('2025-12-13', '2025-12-31'))
    harmonized['was_imputed'] = False
    zeros = (
        harmonized['transport_mode'].isin(['krl', 'kci commuter bandara']) &
        harmonized['date'].isin(pd.to_datetime(['2024-12-16', '2024-12-17'])) &
        (harmonized['daily_passengers'] == 0))
    for idx in harmonized.index[zeros]:
        row = harmonized.loc[idx]
        reference = harmonized.loc[
            harmonized['transport_mode'].eq(row['transport_mode']) &
            harmonized['date'].isin([row['date'] - pd.Timedelta(days=7),
                                    row['date'] + pd.Timedelta(days=7)]) &
            harmonized['daily_passengers'].gt(0), 'daily_passengers']
        if len(reference) == 2:
            harmonized.loc[idx, 'daily_passengers'] = round(reference.median())
            harmonized.loc[idx, 'was_imputed'] = True
    harmonized['day_of_week'] = harmonized['date'].dt.dayofweek
    harmonized['month'] = harmonized['date'].dt.month
    harmonized['is_weekend'] = harmonized['day_of_week'] >= 5
    model_ready = harmonized[['date', 'transport_mode', 'daily_passengers',
                               'rainfall_mm', 'temperature_c', 'day_of_week',
                               'month', 'is_weekend']].copy()
    return joined, harmonized, model_ready
