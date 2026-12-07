import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

spec=importlib.util.spec_from_file_location('weather',Path(__file__).with_name('teduh_weather_sync.py'))
w=importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)

class TestNationwide(unittest.TestCase):
    def test_timezone(self):
        self.assertEqual(w.location_zone('WIB'),'Asia/Jakarta')
        self.assertEqual(w.location_zone('WITA'),'Asia/Makassar')
        self.assertEqual(w.location_zone('WIT'),'Asia/Jayapura')
        self.assertIsNone(w.location_zone(None))

    def test_window_differs_by_location(self):
        now=datetime(2026,12,5,16,tzinfo=timezone.utc)
        a,b=w.local_window(now,'Asia/Jakarta')
        c,d=w.local_window(now,'Asia/Jayapura')
        self.assertEqual(a.isoformat(),'2026-12-04T17:00:00+00:00')
        self.assertEqual(c.isoformat(),'2026-12-05T15:00:00+00:00')
        self.assertEqual((b-a).days,2)

    def test_nonjakarta_and_dedup(self):
        now=datetime(2026,12,5,14,tzinfo=timezone.utc)
        doc={'adm4':'73.71.01.1001','analysis_date':now,'last_seen_at':now,
             'payload':{'data':[{'lokasi':{'adm4':'73.71.01.1001','timezone':'WITA'},
              'cuaca':[[{'datetime':'2026-12-05T03:00:00Z','t':29}]]}]}}
        rows,stats=w.select_current([doc,doc],now)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]['location_timezone'],'Asia/Makassar')

    def test_sql(self):
        self.assertIn('PRIMARY KEY (adm4, valid_at_utc)',w.create_sql())

if __name__=='__main__':unittest.main()
