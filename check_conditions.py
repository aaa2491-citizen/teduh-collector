"""Read-only check: does TEDUH understand every BMKG weather description in the database?

Lists each weather code/description stored in teduh.bmkg_conditions and how advice.py reads it
(heavy / rain / clear / cloud / unknown). It only reads; it never changes the database and
never prints your connection link.

Run from the project folder:  python check_conditions.py
"""
import psycopg
from psycopg.rows import dict_row

from advice import condition_of
from app import app

url = app.config.get("TEDUH_DATABASE_URL")
if not url:
    raise SystemExit("No DATABASE_URL found. Copy .env.example to .env and add the link from Mita.")

with psycopg.connect(url, connect_timeout=15) as conn:
    conn.read_only = True
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("""SELECT weather_code, weather_description_en, weather_description_id
                       FROM teduh.bmkg_conditions ORDER BY weather_code NULLS LAST""")
        rows = cur.fetchall()

unknown = 0
print(f"{'code':>5}  {'TEDUH reads it as':<18} description")
for r in rows:
    kind = condition_of(r)
    unknown += kind == "unknown"
    print(f"{str(r['weather_code']):>5}  {kind:<18} {r['weather_description_en']} / {r['weather_description_id']}")
print(f"\n{len(rows)} conditions, {unknown} not understood"
      + (" -> send this list to Elva/Claude so the rules can be updated." if unknown else ". All good."))
