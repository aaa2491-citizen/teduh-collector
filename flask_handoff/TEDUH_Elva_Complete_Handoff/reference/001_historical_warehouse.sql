-- TEDUH daily analytical warehouse. Run through etl/load_postgres.py.
-- Dates are Asia/Jakarta calendar dates. Forecast slots retain UTC timestamps
-- in the separate public.bmkg_current_forecasts table maintained by weather sync.
CREATE SCHEMA IF NOT EXISTS teduh;

CREATE TABLE IF NOT EXISTS teduh.weather_sources (
    source_code TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    data_kind TEXT NOT NULL,
    forecast_lead_hours INTEGER CHECK (forecast_lead_hours >= 0),
    coverage_area TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS teduh.transport_modes (
    transport_mode TEXT PRIMARY KEY CHECK (btrim(transport_mode) <> '')
);

CREATE TABLE IF NOT EXISTS teduh.weather_daily (
    source_code TEXT NOT NULL REFERENCES teduh.weather_sources(source_code),
    date DATE NOT NULL,
    rainfall_mm DOUBLE PRECISION NOT NULL
        CHECK (rainfall_mm >= 0 AND rainfall_mm < 'Infinity'::float8),
    temperature_c DOUBLE PRECISION NOT NULL
        CHECK (temperature_c > '-Infinity'::float8 AND temperature_c < 'Infinity'::float8),
    humidity_pct DOUBLE PRECISION CHECK (humidity_pct BETWEEN 0 AND 100),
    locations_rainfall INTEGER NOT NULL CHECK (locations_rainfall > 0),
    locations_temperature INTEGER NOT NULL CHECK (locations_temperature > 0),
    locations_humidity INTEGER CHECK (locations_humidity >= 0),
    PRIMARY KEY (source_code, date)
);

CREATE TABLE IF NOT EXISTS teduh.ridership_daily (
    date DATE NOT NULL,
    transport_mode TEXT NOT NULL REFERENCES teduh.transport_modes(transport_mode),
    daily_passengers BIGINT NOT NULL CHECK (daily_passengers >= 0),
    passengers_original BIGINT NOT NULL CHECK (passengers_original >= 0),
    was_adjusted BOOLEAN NOT NULL,
    anomaly_flag BOOLEAN NOT NULL,
    was_imputed BOOLEAN NOT NULL,
    weather_source TEXT NOT NULL DEFAULT 'openmeteo_previous_day1',
    PRIMARY KEY (date, transport_mode),
    FOREIGN KEY (weather_source, date) REFERENCES teduh.weather_daily(source_code, date)
);

CREATE INDEX IF NOT EXISTS ridership_mode_date_idx
    ON teduh.ridership_daily (transport_mode, date);

CREATE TABLE IF NOT EXISTS teduh.etl_loads (
    load_id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    loaded_at_utc TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
    input_files JSONB NOT NULL
);

COMMENT ON TABLE teduh.weather_daily IS
    'Equal-weight mean across the Jakarta reference points used by the existing ETL. Open-Meteo previous-day1 is forecast data; NASA POWER is separate historical modeled weather.';
COMMENT ON COLUMN teduh.weather_daily.rainfall_mm IS
    'Daily precipitation in mm from the existing historical ETL; does not use BMKG tp.';
COMMENT ON COLUMN teduh.ridership_daily.passengers_original IS
    'Harmonized passenger count before imputation; Transjakarta and Mikrotrans are already combined.';
COMMENT ON TABLE teduh.ridership_daily IS
    'Reported mode-level daily ridership from the Satu Data Jakarta source. Preserve source coverage; these are not village-level counts or service capacity.';

CREATE OR REPLACE VIEW teduh.training_daily AS
SELECT
    r.date,
    r.transport_mode,
    r.daily_passengers,
    w.rainfall_mm,
    w.temperature_c,
    w.humidity_pct,
    (EXTRACT(ISODOW FROM r.date)::INTEGER - 1) AS day_of_week,
    EXTRACT(MONTH FROM r.date)::INTEGER AS month,
    (EXTRACT(ISODOW FROM r.date) >= 6) AS is_weekend,
    r.passengers_original,
    r.was_adjusted,
    r.anomaly_flag,
    r.was_imputed,
    r.weather_source
FROM teduh.ridership_daily r
JOIN teduh.weather_daily w
  ON w.source_code = r.weather_source AND w.date = r.date;

CREATE OR REPLACE VIEW teduh.weather_source_comparison AS
SELECT
    o.date,
    o.rainfall_mm AS openmeteo_forecast_rainfall_mm,
    n.rainfall_mm AS nasa_rainfall_mm,
    o.temperature_c AS openmeteo_forecast_temperature_c,
    n.temperature_c AS nasa_temperature_c
FROM teduh.weather_daily o
JOIN teduh.weather_daily n ON n.date = o.date
WHERE o.source_code = 'openmeteo_previous_day1'
  AND n.source_code = 'nasa_power';
