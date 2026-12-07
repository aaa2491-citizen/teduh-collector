-- Retain all source rows, including unresolved duplicates and null counts.
CREATE TABLE IF NOT EXISTS teduh.ppid_sources (
    source_id TEXT PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE,
    file_bytes BIGINT NOT NULL CHECK(file_bytes > 0), report_month DATE NOT NULL,
    granularity TEXT NOT NULL CHECK(granularity IN ('route_day','route_month','service_day')),
    extracted_rows INTEGER NOT NULL CHECK(extracted_rows > 0),
    source_attributes JSONB NOT NULL, CHECK(EXTRACT(DAY FROM report_month)=1)
);
CREATE TABLE IF NOT EXISTS teduh.transit_service_types (
    service_type TEXT PRIMARY KEY,
    transport_mode TEXT NOT NULL REFERENCES teduh.transport_modes(transport_mode)
);
CREATE TABLE IF NOT EXISTS teduh.ppid_route_groups (
    service_type TEXT NOT NULL REFERENCES teduh.transit_service_types(service_type),
    route_code TEXT NOT NULL,
    gtfs_route_id TEXT REFERENCES teduh.transit_routes(route_id),
    match_status TEXT NOT NULL, historical_validity TEXT NOT NULL,
    source_attributes JSONB NOT NULL, PRIMARY KEY(service_type,route_code)
);
CREATE INDEX IF NOT EXISTS ppid_route_groups_gtfs_idx ON teduh.ppid_route_groups(gtfs_route_id);
CREATE TABLE IF NOT EXISTS teduh.ppid_route_daily (
    record_id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES teduh.ppid_sources(source_id),
    date DATE NOT NULL, service_type TEXT NOT NULL, route_code TEXT NOT NULL,
    passengers BIGINT NOT NULL CHECK(passengers >= 0),
    source_page INTEGER NOT NULL CHECK(source_page >= 0), source_sheet TEXT NOT NULL,
    source_row INTEGER NOT NULL CHECK(source_row > 0), source_cell TEXT NOT NULL,
    quality_flags TEXT[] NOT NULL DEFAULT '{}', source_attributes JSONB NOT NULL,
    FOREIGN KEY(service_type,route_code) REFERENCES teduh.ppid_route_groups(service_type,route_code),
    UNIQUE(source_id,source_page,source_sheet,source_row)
);
CREATE INDEX IF NOT EXISTS ppid_route_daily_route_date_idx ON teduh.ppid_route_daily(service_type,route_code,date);
CREATE INDEX IF NOT EXISTS ppid_route_daily_date_idx ON teduh.ppid_route_daily(date);
CREATE TABLE IF NOT EXISTS teduh.ppid_route_monthly (
    record_id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES teduh.ppid_sources(source_id),
    month DATE NOT NULL CHECK(EXTRACT(DAY FROM month)=1),
    service_type TEXT NOT NULL, route_code TEXT NOT NULL,
    passengers BIGINT CHECK(passengers >= 0),
    source_page INTEGER NOT NULL CHECK(source_page >= 0), source_sheet TEXT NOT NULL,
    source_row INTEGER NOT NULL CHECK(source_row > 0), source_cell TEXT NOT NULL,
    quality_flags TEXT[] NOT NULL DEFAULT '{}', source_attributes JSONB NOT NULL,
    FOREIGN KEY(service_type,route_code) REFERENCES teduh.ppid_route_groups(service_type,route_code),
    UNIQUE(source_id,source_page,source_sheet,source_row)
);
CREATE INDEX IF NOT EXISTS ppid_route_monthly_group_idx ON teduh.ppid_route_monthly(month,service_type,route_code);
CREATE TABLE IF NOT EXISTS teduh.ppid_service_daily (
    record_id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES teduh.ppid_sources(source_id),
    date DATE NOT NULL, service_type TEXT NOT NULL REFERENCES teduh.transit_service_types(service_type),
    passengers BIGINT NOT NULL CHECK(passengers >= 0),
    source_page INTEGER NOT NULL CHECK(source_page >= 0), source_sheet TEXT NOT NULL,
    source_row INTEGER NOT NULL CHECK(source_row > 0), source_cell TEXT NOT NULL,
    quality_flags TEXT[] NOT NULL DEFAULT '{}', source_attributes JSONB NOT NULL,
    UNIQUE(source_id,source_page,source_sheet,source_row)
);
CREATE TABLE IF NOT EXISTS teduh.ppid_audit_records (
    dataset_name TEXT NOT NULL, record_number INTEGER NOT NULL CHECK(record_number > 0),
    source_id TEXT REFERENCES teduh.ppid_sources(source_id), record_data JSONB NOT NULL,
    PRIMARY KEY(dataset_name,record_number)
);

-- Views keep every conflicting row in storage while excluding ambiguous monthly keys.
CREATE OR REPLACE VIEW teduh.ppid_route_monthly_unique AS
SELECT * FROM (
    SELECT r.*,COUNT(*) OVER(PARTITION BY month,service_type,route_code) AS versions_for_key
    FROM teduh.ppid_route_monthly r
) q WHERE versions_for_key=1;
CREATE OR REPLACE VIEW teduh.ppid_route_monthly_conflicts AS
SELECT * FROM (
    SELECT r.*,COUNT(*) OVER(PARTITION BY month,service_type,route_code) AS versions_for_key
    FROM teduh.ppid_route_monthly r
) q WHERE versions_for_key>1;

CREATE OR REPLACE VIEW teduh.ppid_route_training_daily AS
SELECT r.record_id,r.source_id,r.date,r.service_type,r.route_code,g.gtfs_route_id,
       r.passengers,w.source_code AS weather_source,s.data_kind AS weather_kind,
       w.rainfall_mm,w.temperature_c,w.humidity_pct,
       EXTRACT(ISODOW FROM r.date)::INTEGER-1 AS day_of_week,
       EXTRACT(MONTH FROM r.date)::INTEGER AS month,
       EXTRACT(ISODOW FROM r.date)>=6 AS is_weekend,
       (g.gtfs_route_id IS NOT NULL) AS has_current_route_reference,
       r.quality_flags
FROM (
    SELECT x.*,COUNT(*) OVER(PARTITION BY date,service_type,route_code) AS versions_for_key
    FROM teduh.ppid_route_daily x
) r
JOIN teduh.ppid_route_groups g USING(service_type,route_code)
JOIN teduh.weather_daily w ON w.date=r.date AND w.source_code='openmeteo_previous_day1'
JOIN teduh.weather_sources s USING(source_code)
WHERE r.versions_for_key=1;

CREATE OR REPLACE VIEW teduh.route_weather_current AS
SELECT rd.route_id,rd.route_short_name,rd.route_long_name,
       l.adm3,rd.kecamatan,l.adm4,l.village,f.analysis_date_utc,f.valid_at_utc,
       f.temperature_c,f.precipitation_raw,f.weather_description_en,f.last_seen_at_utc
FROM teduh.route_districts rd
JOIN teduh.locations l ON l.adm3=rd.adm3
JOIN public.bmkg_current_forecasts f ON f.adm4=l.adm4;

COMMENT ON TABLE teduh.ppid_route_daily IS 'Daily source route/group passenger counts. These are demand observations, not capacity or district-level boarding counts.';
COMMENT ON TABLE teduh.ppid_route_monthly IS 'All source rows retained. Nullable counts preserve literal dashes. Source-line primary keys preserve conflicting route-month versions.';
COMMENT ON VIEW teduh.ppid_route_training_daily IS 'Daily PPID ridership joined to Jakarta citywide previous-day Open-Meteo forecasts by Jakarta date. Not local observed weather, hourly demand or BMKG historical observations.';
COMMENT ON VIEW teduh.route_weather_current IS 'Current forecasts for villages in districts served by a route. This geographic association is not observed route or district passenger allocation.';
