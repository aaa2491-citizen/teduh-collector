-- One-time reference import. GTFS times are TEXT because times after 24:00 are valid.
CREATE SCHEMA IF NOT EXISTS teduh;
CREATE TABLE IF NOT EXISTS teduh.districts (
    adm3 TEXT PRIMARY KEY, kecamatan TEXT NOT NULL, city TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS teduh.locations (
    adm4 TEXT PRIMARY KEY,
    adm3 TEXT NOT NULL REFERENCES teduh.districts(adm3),
    village TEXT NOT NULL,
    latitude DOUBLE PRECISION CHECK(latitude BETWEEN -90 AND 90),
    longitude DOUBLE PRECISION CHECK(longitude BETWEEN -180 AND 180),
    location_timezone TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS locations_adm3_idx ON teduh.locations(adm3);
CREATE TABLE IF NOT EXISTS teduh.transit_feeds (
    feed_id TEXT PRIMARY KEY, source_url TEXT NOT NULL, license_status TEXT NOT NULL,
    source_attributes JSONB NOT NULL
);
CREATE TABLE IF NOT EXISTS teduh.transit_routes (
    route_id TEXT PRIMARY KEY, feed_id TEXT NOT NULL REFERENCES teduh.transit_feeds(feed_id),
    route_short_name TEXT, route_long_name TEXT NOT NULL, route_desc TEXT,
    gtfs_route_type INTEGER NOT NULL,
    transport_mode TEXT NOT NULL REFERENCES teduh.transport_modes(transport_mode),
    source_status TEXT NOT NULL, license_status TEXT NOT NULL,
    capacity_passengers INTEGER CHECK(capacity_passengers > 0),
    capacity_status TEXT NOT NULL, capacity_basis TEXT, capacity_source_url TEXT,
    source_attributes JSONB NOT NULL
);
CREATE TABLE IF NOT EXISTS teduh.transit_stops (
    stop_id TEXT PRIMARY KEY, feed_id TEXT NOT NULL REFERENCES teduh.transit_feeds(feed_id),
    stop_name TEXT NOT NULL, latitude DOUBLE PRECISION NOT NULL CHECK(latitude BETWEEN -90 AND 90),
    longitude DOUBLE PRECISION NOT NULL CHECK(longitude BETWEEN -180 AND 180),
    parent_station TEXT, location_type TEXT, district_status TEXT NOT NULL,
    source_attributes JSONB NOT NULL
);
CREATE TABLE IF NOT EXISTS teduh.stop_districts (
    stop_id TEXT NOT NULL REFERENCES teduh.transit_stops(stop_id),
    adm3 TEXT NOT NULL REFERENCES teduh.districts(adm3), match_method TEXT NOT NULL,
    PRIMARY KEY(stop_id,adm3)
);
CREATE INDEX IF NOT EXISTS stop_districts_adm3_idx ON teduh.stop_districts(adm3);
CREATE TABLE IF NOT EXISTS teduh.route_stops (
    route_id TEXT NOT NULL REFERENCES teduh.transit_routes(route_id),
    stop_id TEXT NOT NULL REFERENCES teduh.transit_stops(stop_id),
    PRIMARY KEY(route_id,stop_id)
);
CREATE INDEX IF NOT EXISTS route_stops_stop_idx ON teduh.route_stops(stop_id);
CREATE TABLE IF NOT EXISTS teduh.service_calendar (
    service_id TEXT PRIMARY KEY, feed_id TEXT NOT NULL REFERENCES teduh.transit_feeds(feed_id),
    start_date DATE NOT NULL, end_date DATE NOT NULL,
    monday SMALLINT NOT NULL CHECK(monday IN (0,1)), tuesday SMALLINT NOT NULL CHECK(tuesday IN (0,1)),
    wednesday SMALLINT NOT NULL CHECK(wednesday IN (0,1)), thursday SMALLINT NOT NULL CHECK(thursday IN (0,1)),
    friday SMALLINT NOT NULL CHECK(friday IN (0,1)), saturday SMALLINT NOT NULL CHECK(saturday IN (0,1)),
    sunday SMALLINT NOT NULL CHECK(sunday IN (0,1)), source_attributes JSONB NOT NULL,
    CHECK(end_date >= start_date)
);
CREATE TABLE IF NOT EXISTS teduh.transit_trips (
    trip_id TEXT PRIMARY KEY, route_id TEXT NOT NULL REFERENCES teduh.transit_routes(route_id),
    service_id TEXT NOT NULL REFERENCES teduh.service_calendar(service_id),
    direction_id TEXT, trip_headsign TEXT, source_attributes JSONB NOT NULL
);
CREATE INDEX IF NOT EXISTS transit_trips_route_idx ON teduh.transit_trips(route_id);
CREATE TABLE IF NOT EXISTS teduh.transit_stop_times (
    trip_id TEXT NOT NULL REFERENCES teduh.transit_trips(trip_id),
    stop_sequence INTEGER NOT NULL CHECK(stop_sequence >= 0),
    stop_id TEXT NOT NULL REFERENCES teduh.transit_stops(stop_id),
    arrival_time TEXT NOT NULL, departure_time TEXT NOT NULL, source_attributes JSONB NOT NULL,
    PRIMARY KEY(trip_id,stop_sequence)
);
CREATE INDEX IF NOT EXISTS transit_stop_times_stop_idx ON teduh.transit_stop_times(stop_id);
CREATE TABLE IF NOT EXISTS teduh.service_frequencies (
    trip_id TEXT NOT NULL REFERENCES teduh.transit_trips(trip_id),
    start_time TEXT NOT NULL, end_time TEXT NOT NULL,
    headway_secs INTEGER NOT NULL CHECK(headway_secs > 0), exact_times SMALLINT CHECK(exact_times IN (0,1)),
    source_attributes JSONB NOT NULL, PRIMARY KEY(trip_id,start_time,end_time)
);
CREATE OR REPLACE VIEW teduh.route_districts AS
SELECT r.route_id,r.transport_mode,r.route_short_name,r.route_long_name,
       d.adm3,d.kecamatan,d.city,COUNT(DISTINCT rs.stop_id) AS stops_in_district
FROM teduh.transit_routes r
JOIN teduh.route_stops rs USING(route_id)
JOIN teduh.stop_districts sd USING(stop_id)
JOIN teduh.districts d USING(adm3)
GROUP BY r.route_id,r.transport_mode,r.route_short_name,r.route_long_name,d.adm3,d.kecamatan,d.city;

-- Connect the already-published BMKG table using its real location identifiers.
-- A new installation can run this migration after its first weather sync.
DO $$ BEGIN
IF to_regclass('public.bmkg_current_forecasts') IS NOT NULL THEN
    INSERT INTO teduh.districts(adm3,kecamatan,city)
    SELECT DISTINCT ON(adm3) adm3,district,city FROM public.bmkg_current_forecasts
    WHERE adm3 IS NOT NULL AND adm3 <> '' ORDER BY adm3,analysis_date_utc DESC
    ON CONFLICT(adm3) DO NOTHING;
    INSERT INTO teduh.locations(adm4,adm3,village,latitude,longitude,location_timezone)
    SELECT DISTINCT ON(adm4) adm4,adm3,village,latitude,longitude,location_timezone
    FROM public.bmkg_current_forecasts ORDER BY adm4,analysis_date_utc DESC
    ON CONFLICT(adm4) DO NOTHING;
    IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='public.bmkg_current_forecasts'::regclass
                  AND conname='bmkg_current_location_fk') THEN
        ALTER TABLE public.bmkg_current_forecasts ADD CONSTRAINT bmkg_current_location_fk
          FOREIGN KEY(adm4) REFERENCES teduh.locations(adm4);
    END IF;
END IF;
END $$;
COMMENT ON TABLE teduh.transit_routes IS 'Static GTFS reference; route geometry is not verified for historical PPID dates. Capacity is null until independently verified.';
COMMENT ON TABLE teduh.transit_stop_times IS 'Scheduled trip templates, not observed vehicle movements or passenger counts. Times can exceed 24:00.';
