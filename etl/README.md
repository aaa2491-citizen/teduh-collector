# TEDUH — BMKG cleaning → PostgreSQL integration

This package **does not change Anne & Daniel's public GitHub collector**. That collector updates `teduh_raw.bmkg_forecasts` in MongoDB. Your existing `transformed_rows()` function is reused for all subsequent BMKG records.

## One-time setup (Mita's PostgreSQL)

1. Place these four Python scripts **beside your existing `.env` in `teduh_process/`**; do not overwrite your previously tested full ETL unnecessarily. The enclosed full ETL copy exists only to make the package self-contained. The `outputs/` directory stays where it is.
2. Install dependencies: `python -m pip install -r requirements.txt`.
3. Mita supplies an **authorized PostgreSQL connection string** as `DATABASE_URL` in your local `.env` or the scheduler's secret store. Do not share it in chat, GitHub or Drive. Keep `MONGO_URI` in `.env` as before. **Do not run the PostgreSQL commands until Mita confirms the destination table and permissions.**
4. For an initial load, on the authorized machine with access to your **full cleaned CSV**:
   ```bash
   python teduh_postgres_sync.py --csv outputs/nationwide_bmkg_forecast_clean.csv
   ```
5. After the initial load, to clean the latest raw records and automatically write to PostgreSQL in one command:
   ```bash
   python teduh_bmkg_sync.py --lookback-hours 48
   ```
   You can also reimport an existing incremental CSV with:
   ```bash
   python teduh_postgres_sync.py --csv outputs/incremental/bmkg_incremental_YOUR_TIMESTAMP.csv
   ```

## Database contract

Table: `public.bmkg_forecasts_clean`; primary key `(adm4, analysis_date_utc, valid_at_utc)`, with numeric columns typed `DOUBLE PRECISION` and timestamps `TIMESTAMPTZ`. Columns exactly match the full and incremental CSVs. A location/valid-time index supports forecast lookup. `INSERT ... ON CONFLICT DO UPDATE` makes overlapping syncs safe. Incoming versions are not allowed to overwrite a version with a later `last_seen_at_utc` value.

**Important:** Mita may already have a PostgreSQL schema. If so, adapt `schema_sql()` and `merge_sql()` to match hers; don't create a duplicate production table. The script creates a staging table and performs bulk COPY/upsert in committed 10,000-row chunks. If interrupted, rerunning the same file safely continues because of upserts. It does *not* remove historic rows or automatically erase expired forecast periods.

## Scheduling

The collector in `teduh-collector` is scheduled at **12:30 UTC daily**; it performs Jakarta first, then a rolling national collection. **Don't run `sync.py` in parallel with the collector if you require all of that day's updates.** Ideally run sync after the collector completes, on a runner allowed to access both databases. Set `MONGO_URI` and `DATABASE_URL` as scheduler secrets. The daily 48-hour overlap is intentional. GitHub scheduling is best effort, not guaranteed; track failed runs. For outages beyond 48 hours, run `--since` to backfill (subject to the national collection's 14-day MongoDB TTL).

A separate repo or an existing authorized server can host the sync; no GitHub login to your friend's repo is required. Your local Mac can also run it manually.

## Limitations

- The national collector performs a rolling sweep, **not a simultaneous refresh of all 82,557 locations**. The app must check freshness by location and filter future forecast times.
- `analysis_date_utc` and `valid_at_utc` must be interpreted as UTC. UI shows local time by `location_timezone`.
- Precipitation (`tp`) accumulation semantics require source confirmation before reporting daily rainfall totals.
- Historic 1.41GB uncompressed CSV size **does not equal PostgreSQL stored size**; measure database size separately.
- Current pipeline only automates BMKG weather. Historical Open-Meteo and Jakarta ridership are separate datasets and do not need daily BMKG refresh.
- This is an integration handoff, not a successfully deployed database or scheduler. Confirm real connection, permissions, indexing and end-to-end Flask queries with Mita.
