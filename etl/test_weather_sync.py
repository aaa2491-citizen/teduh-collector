"""Small offline tests for TEDUH current-forecast cleaning. Run from repository root."""
import importlib.util
import unittest
from datetime import datetime, timezone
from pathlib import Path

path = Path(__file__).resolve().parent / "teduh_weather_sync.py"
spec = importlib.util.spec_from_file_location("teduh_weather_sync", path)
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


class WeatherSyncTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 5, 14, tzinfo=timezone.utc)
        self.doc = {
            "adm4": "31.71.01.1001",
            "analysis_date": self.now,
            "last_seen_at": self.now,
            "payload": {"data": [{
                "lokasi": {"adm4": "31.71.01.1001", "desa": "Sample"},
                "cuaca": [[{"datetime": "2026-12-05T03:00:00Z", "t": 28, "hu": 80}]],
            }]},
        }

    def test_jakarta_day_boundaries(self):
        start, end = sync.local_window(self.now)
        self.assertEqual(start.isoformat(), "2026-12-04T17:00:00+00:00")
        self.assertEqual(end.isoformat(), "2026-12-06T17:00:00+00:00")

    def test_clean_and_dedup(self):
        rows, stats = sync.select_current([self.doc, self.doc], self.now)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["temperature_c"], 28)
        self.assertEqual(stats["documents"], 2)

    def test_excludes_outside_window(self):
        self.doc["payload"]["data"][0]["cuaca"][0][0]["datetime"] = "2026-12-08T03:00:00Z"
        rows, _ = sync.select_current([self.doc], self.now)
        self.assertEqual(rows, [])

    def test_sql_contract(self):
        self.assertIn("PRIMARY KEY (adm4, valid_at_utc)", sync.create_sql())
        self.assertEqual(sync.pg_type("temperature_c"), "DOUBLE PRECISION")


if __name__ == "__main__":
    unittest.main()
