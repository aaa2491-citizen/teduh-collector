"""Read-only: find places with a sunny day in the stored BMKG forecasts (good for a demo recording).

A place qualifies when, between 06:00 and 18:00 local time on the chosen day:
  * no forecast mentions rain, showers or thunderstorms, and
  * at least 3 forecasts are clear or partly cloudy (what TEDUH shows as "sunny").
Jakarta and nearby places are listed first, because the transport tiles only appear there.

Run from the teduh folder:
    python find_sunny.py              (today in Jakarta)
    python find_sunny.py tomorrow
    python find_sunny.py 2026-12-11
It only reads the database and never prints your connection link.
"""
import datetime as dt
import sys

import psycopg
from psycopg.rows import dict_row

from app import app

RAIN = "(c.weather_code IN ('60','61','63','65','80','81','82','95','97') OR c.weather_description_en ILIKE ANY (ARRAY['%%rain%%','%%shower%%','%%thunder%%','%%drizzle%%']) OR c.weather_description_id ILIKE ANY (ARRAY['%%hujan%%','%%petir%%','%%gerimis%%']))"
CLEAR = "(c.weather_code IN ('0','1','100','101') OR c.weather_description_en ILIKE ANY (ARRAY['%%clear%%','%%sunny%%','%%partly%%']) OR c.weather_description_id ILIKE '%%cerah%%')"

arg = (sys.argv[1] if len(sys.argv) > 1 else "today").lower()
today = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7)).date()
day = today if arg == "today" else today + dt.timedelta(days=1) if arg == "tomorrow" else dt.date.fromisoformat(arg)

url = app.config.get("TEDUH_DATABASE_URL")
if not url:
    raise SystemExit("No DATABASE_URL found. Copy .env.example to .env and add the link from Mita.")

SQL = f"""
WITH latest AS (
  SELECT DISTINCT ON (i.adm4) i.issue_id, i.adm4
  FROM teduh.bmkg_archive_issues i
  WHERE i.analysis_date_utc >= now() - interval '3 days'
  ORDER BY i.adm4, i.analysis_date_utc DESC, i.last_seen_at_utc DESC NULLS LAST),
day AS (
  SELECT l.adm4, {RAIN} AS rain, {CLEAR} AS clear
  FROM latest l
  JOIN teduh.bmkg_archive_slots s USING (issue_id)
  JOIN teduh.bmkg_conditions c USING (condition_id)
  JOIN teduh.locations loc ON loc.adm4 = l.adm4,
  LATERAL (SELECT (s.valid_at_utc AT TIME ZONE 'UTC')
                  + make_interval(hours => substring(loc.location_timezone, 1, 3)::int) AS t) lt
  WHERE lt.t::date = %(day)s AND extract(hour FROM lt.t) BETWEEN 6 AND 17)
SELECT d.adm4, loc.village, ds.kecamatan, ci.city, p.province, ci.is_jabodetabek,
       count(*) FILTER (WHERE d.clear) AS clear_forecasts, count(*) AS forecasts
FROM day d
JOIN teduh.locations loc ON loc.adm4 = d.adm4
JOIN teduh.districts ds USING (adm3) JOIN teduh.cities ci USING (adm2) JOIN teduh.provinces p USING (adm1)
GROUP BY d.adm4, loc.village, ds.kecamatan, ci.city, p.province, ci.is_jabodetabek
HAVING bool_or(d.rain) IS FALSE AND count(*) FILTER (WHERE d.clear) >= 3
ORDER BY ci.is_jabodetabek DESC, count(*) FILTER (WHERE d.clear) DESC, p.province, loc.village
LIMIT 15"""

with psycopg.connect(url, connect_timeout=20) as conn:
    conn.read_only = True
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SET LOCAL statement_timeout = 120000")
        cur.execute(SQL, {"day": day})
        rows = cur.fetchall()

print(f"Sunny places on {day:%A %d %b %Y} (06:00-18:00 local, no rain forecast):\n")
if not rows:
    print("None found. Try another day, e.g.  python find_sunny.py tomorrow")
for r in rows:
    tag = "  [Jakarta area: transport tiles show]" if r["is_jabodetabek"] else ""
    print(f"  {r['village']} - {r['kecamatan']}, {r['city']}, {r['province']}"
          f"  ({r['clear_forecasts']} of {r['forecasts']} forecasts clear){tag}")
print("\nIn TEDUH: pick that day, 'All day', and type the village name in step 3.")
