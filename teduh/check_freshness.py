"""Read-only check: how recent are the BMKG forecasts stored in the database?

Shows, for a few places, the newest forecast issue stored and the last day it covers.
It only reads; it never changes the database and never prints your connection link.

Run from the teduh folder:  python check_freshness.py
Add place names to check others:  python check_freshness.py "Dauh Puri" Sanur Melawai
"""
import sys

import psycopg
from psycopg.rows import dict_row

from app import app

url = app.config.get("TEDUH_DATABASE_URL")
if not url:
    raise SystemExit("No DATABASE_URL found. Copy .env.example to .env and add the link from Mita.")
names = sys.argv[1:] or ["Melawai", "Dauh Puri", "Sanur"]

with psycopg.connect(url, connect_timeout=20) as conn:
    conn.read_only = True
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SET LOCAL statement_timeout = 60000")
        cur.execute("""SELECT MAX(analysis_date_utc) AS newest_issue, MAX(retrieved_at_utc) AS newest_download
                       FROM teduh.bmkg_archive_issues""")
        overall = cur.fetchone()
        print(f"Whole database: newest forecast issue {overall['newest_issue']}, "
              f"last downloaded {overall['newest_download']}\n")
        for name in names:
            cur.execute("""SELECT l.adm4, l.village, l.location_timezone FROM teduh.locations l
                           WHERE l.village ILIKE %s ORDER BY l.adm4 LIMIT 1""", (name,))
            loc = cur.fetchone()
            if not loc:
                print(f"{name}: not found in teduh.locations"); continue
            cur.execute("""SELECT MAX(i.analysis_date_utc) AS newest_issue, MAX(s.valid_at_utc) AS last_slot
                           FROM teduh.bmkg_archive_issues i JOIN teduh.bmkg_archive_slots s USING(issue_id)
                           WHERE i.adm4 = %s""", (loc["adm4"],))
            row = cur.fetchone()
            print(f"{loc['village']} ({loc['adm4']}, UTC{loc['location_timezone']}): "
                  f"newest issue {row['newest_issue']}, forecasts run until {row['last_slot']}")
print("\nIf 'forecasts run until' is before today, the stored data is out of date: "
      "live refresh (TEDUH_REFRESH_WEATHER=true) or a new collection by Mita is needed.")
