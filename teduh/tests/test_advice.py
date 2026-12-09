"""Tests for advice.py, using made-up data (no database needed).
Run from the project folder:  python -m unittest discover tests -v"""
import datetime as dt
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from advice import advise, condition_of, make_range                       # noqa: E402
from locate import nearest                                                 # noqa: E402
from fake_data import MIXED_HEAVY, MIXED_RAIN, SUNNY, item                 # noqa: E402
from teduh_backend.teduh_ridership import RidershipPredictor               # noqa: E402

DAY = "2026-12-08"
MORNING = dt.datetime(2026, 12, 7, 22, 0, tzinfo=dt.timezone.utc)          # 05:00 WIB on DAY
MODEL = RidershipPredictor(Path(__file__).resolve().parent.parent / "teduh_backend" / "teduh_ridership_model.json")


def run(items, start=None, end=None, now=MORNING, ridership="model"):
    rid = MODEL.predict(DAY) if ridership == "model" else ridership
    return advise(items, rid, DAY, start, end, now_utc=now)


class Conditions(unittest.TestCase):
    def test_bmkg_descriptions(self):
        self.assertEqual(condition_of({"weather_code": "63"}), "heavy")
        self.assertEqual(condition_of({"weather_description_en": "Thunderstorm"}), "heavy")
        self.assertEqual(condition_of({"weather_description_id": "Hujan Ringan"}), "rain")
        self.assertEqual(condition_of({"weather_description_en": "Partly Cloudy"}), "clear")
        self.assertEqual(condition_of({"weather_description_id": "Berawan Tebal"}), "cloud")
        self.assertEqual(condition_of({}), "unknown")          # missing never becomes "no rain"
        # BMKG codes 1 and 2 are both "Cerah Berawan / Partly Cloudy": sunny in daylight
        self.assertEqual(condition_of({"weather_code": "2", "weather_description_id": "Cerah Berawan"}), "clear")
        self.assertEqual(condition_of({"weather_code": "3", "weather_description_id": "Berawan"}), "cloud")


class Advice(unittest.TestCase):
    def test_sunny_day(self):
        out = run([item("31.74.07.1001", DAY, SUNNY), item("31.73.03.1008", DAY, SUNNY)])
        s = out["summary"]
        self.assertEqual(s["headline"], "Sunny at all your places.")
        self.assertEqual(s["sub"], "No rain forecast at any of your places all day.")
        self.assertIn("Wear sunblock", [a["text"] for a in s["actions"]])
        self.assertNotIn("dry everywhere", s["sub"].lower())

    def test_cloudy_day_says_cloudy(self):
        cloudy = ["3", "3", "3", "4", "3", "3", "3", "3"]           # Berawan / Berawan Tebal all day
        out = run([item("31.74.07.1001", DAY, cloudy)])
        self.assertEqual(out["summary"]["headline"], "Cloudy, no rain at Melawai all day.")
        self.assertTrue(out["places"][0]["look"]["cloudy"])
        self.assertNotIn("Wear sunblock", [a["text"] for a in out["summary"]["actions"]])
        night = ["0", "0", "3", "3", "3", "3", "0", "0"]
        out = run([item("31.74.07.1001", DAY, night)], "19:00", "22:00")      # clear at night: not "cloudy"
        self.assertEqual(out["summary"]["headline"], "No rain forecast at Melawai from 19:00 to 22:00.")

    def test_heavy_rain_is_hedged(self):
        out = run([item("31.74.07.1001", DAY, MIXED_HEAVY)])
        s = out["summary"]
        self.assertEqual(s["headline"], "Heavy rain at Melawai around 16:00.")
        self.assertIn("Heavy rain: watch for flooding", [a["text"] for a in s["actions"]])
        self.assertTrue(s["sub"].startswith("Best time to go out: 06:00–16:00 WIB"))
        self.assertEqual(out["places"][0]["story"]["text"], "Sunny until 16:00, then heavy rain until 22:00 WIB.")

    def test_light_rain_no_flood_warning(self):
        s = run([item("31.74.07.1001", DAY, MIXED_RAIN)])["summary"]
        self.assertNotIn("Heavy rain: watch for flooding", [a["text"] for a in s["actions"]])

    def test_time_range_uses_nearest_forecast(self):
        out = run([item("31.74.07.1001", DAY, MIXED_HEAVY)], "15:00", "18:00")
        chosen = [x["time"] for x in out["places"][0]["slots"] if x["chosen"]]
        self.assertEqual(chosen, ["13:00", "16:00"])      # 13:00 covers 13-16, 16:00 covers 16-19
        self.assertIn("Go before 16:00", [a["text"] for a in out["summary"]["actions"]])
        self.assertEqual(make_range("09:30", "09:30")["label"], "09:30")

    def test_range_counts_rain_already_falling_at_the_start(self):
        codes = ["3", "0", "61", "0", "0", "0", "0", "3"]         # rain in the 07:00 forecast (07:00-10:00)
        out = run([item("31.74.07.1001", DAY, codes)], "09:35", "11:00")
        chosen = [x["time"] for x in out["places"][0]["slots"] if x["chosen"]]
        self.assertEqual(chosen, ["07:00", "10:00"])
        self.assertEqual(out["places"][0]["look"]["sky"], "rain")
        self.assertIn("Bring an umbrella", [a["text"] for a in out["summary"]["actions"]])

    def test_range_headline_says_when_rain_starts(self):
        # the user picks 07:45-16:00; rain only in the 13:00 forecast (13:00-16:00)
        codes = ["3", "0", "0", "0", "61", "0", "0", "3"]
        s = run([item("31.74.07.1001", DAY, codes)], "07:45", "16:00")["summary"]
        self.assertEqual(s["headline"], "Rain at Melawai from 13:00.")              # not "from 07:45 to 16:00"
        self.assertEqual(s["sub"], "Best time to go out: 07:45–13:00 WIB, no rain forecast.")   # inside the range
        self.assertIn("Go before 13:00", [a["text"] for a in s["actions"]])
        # rain that stops before the range ends gets an end time too
        codes = ["3", "0", "0", "61", "0", "0", "0", "3"]                      # rain 10:00-13:00
        s = run([item("31.74.07.1001", DAY, codes)], "07:45", "16:00")["summary"]
        self.assertEqual(s["headline"], "Rain at Melawai from 10:00 to 13:00.")
        self.assertEqual(s["sub"], "Best time to go out: 07:45–10:00 or 13:00–16:00 WIB, no rain forecast.")
        # rain for the whole range: say so, then point to the dry times of the day
        s = run([item("31.74.07.1001", DAY, codes)], "10:00", "13:00")["summary"]
        self.assertEqual(s["headline"], "Rain at Melawai from 10:00.")
        self.assertTrue(s["sub"].startswith("Rain is forecast for all of your time."))

    def test_missing_forecast_is_not_no_rain(self):
        codes = SUNNY[:4] + [None] * 4
        out = run([item("31.74.07.1001", DAY, codes)])
        self.assertEqual(out["summary"]["sub"], "Best time to go out: 06:00–13:00 WIB, no rain forecast.")

    def test_outside_jakarta_hides_transport(self):
        s = run([item("51.71.03.1007", DAY, SUNNY)])["summary"]
        self.assertIsNone(s["transit"])
        self.assertEqual(s["tz"], "WITA")

    def test_ridership_unavailable_is_not_usual(self):
        s = run([item("31.74.07.1001", DAY, SUNNY)], ridership=None)["summary"]
        self.assertEqual(s["transit"]["status"], "unavailable")
        self.assertFalse(any("busy" in a["text"] or "quieter" in a["text"] for a in s["actions"]))

    def test_transit_chip_reports_how_busy(self):
        rid = MODEL.predict(DAY)
        rid["modes"][2]["demand_label"] = "Busier"                  # KRL
        s = run([item("31.74.07.1001", DAY, SUNNY)], ridership=rid)["summary"]
        self.assertEqual(s["actions"][0]["text"], "KRL busier than usual")
        calm = run([item("31.74.07.1001", DAY, SUNNY)])["summary"]
        self.assertEqual(calm["actions"][0]["text"], "Trains and buses as busy as usual")
        self.assertFalse(any("Drive" in a["text"] for a in calm["actions"]))

    def test_weather_error_keeps_other_places(self):
        out = run([{"adm4": "31.74.07.1001", "status_code": 503, "body": {}}, item("31.73.03.1008", DAY, SUNNY)])
        self.assertEqual(out["places"][0]["status"], "error")
        self.assertEqual(out["summary"]["headline"], "Sunny at Kebon Jeruk all day.")

    def test_past_hours_today(self):
        now = dt.datetime(2026, 12, 8, 10, 0, tzinfo=dt.timezone.utc)      # 17:00 WIB
        out = run([item("31.74.07.1001", DAY, MIXED_HEAVY)], now=now)
        self.assertEqual(out["summary"]["headline"], "Heavy rain at Melawai until 22:00.")
        self.assertEqual(out["summary"]["sub"], "Rain is forecast for the rest of today.")


class Location(unittest.TestCase):
    POINTS = [("31.74.07.1001", -6.2443, 106.8010), ("51.71.03.1007", -8.6783, 115.2631)]

    def test_nearest_village(self):
        found = nearest(self.POINTS, -6.25, 106.80)
        self.assertEqual(found["adm4"], "31.74.07.1001")
        self.assertTrue(found["covered"])

    def test_far_away_is_not_covered(self):
        found = nearest(self.POINTS, 40.81, -73.96)          # New York
        self.assertFalse(found["covered"])


if __name__ == "__main__":
    unittest.main()
