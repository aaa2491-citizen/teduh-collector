"""Made-up backend responses for testing advice.py without the database.
The shapes copy what teduh_backend/weather_queries.py returns. The weather values are invented."""
import datetime as dt

PLACES = {
    "31.74.07.1001": dict(village="Melawai", kecamatan="Kebayoran Baru", city="Kota Jakarta Selatan",
                          province="DKI Jakarta", location_timezone="+0700", timezone_iana="Asia/Jakarta",
                          is_jabodetabek=True, has_transport_reference=True),
    "31.73.03.1008": dict(village="Kebon Jeruk", kecamatan="Kebon Jeruk", city="Kota Jakarta Barat",
                          province="DKI Jakarta", location_timezone="+0700", timezone_iana="Asia/Jakarta",
                          is_jabodetabek=True, has_transport_reference=True),
    "31.71.01.1001": dict(village="Gambir", kecamatan="Gambir", city="Kota Jakarta Pusat",
                          province="DKI Jakarta", location_timezone="+0700", timezone_iana="Asia/Jakarta",
                          is_jabodetabek=True, has_transport_reference=True),
    "51.71.03.1007": dict(village="Sanur", kecamatan="Denpasar Selatan", city="Kota Denpasar",
                          province="Bali", location_timezone="+0800", timezone_iana="Asia/Makassar",
                          is_jabodetabek=False, has_transport_reference=False),
    "91.71.03.1002": dict(village="Hamadi", kecamatan="Jayapura Selatan", city="Kota Jayapura",
                          province="Papua", location_timezone="+0900", timezone_iana="Asia/Jayapura",
                          is_jabodetabek=False, has_transport_reference=False),
}

CONDITIONS = {   # code: (English, Indonesian), as BMKG writes them
    "0": ("Clear Skies", "Cerah"), "1": ("Partly Cloudy", "Cerah Berawan"), "3": ("Mostly Cloudy", "Berawan"),
    "4": ("Overcast", "Berawan Tebal"), "60": ("Light Rain", "Hujan Ringan"), "61": ("Rain", "Hujan Sedang"),
    "63": ("Heavy Rain", "Hujan Lebat"), "95": ("Thunderstorm", "Hujan Petir"),
}

OFFSET = {"+0700": 7, "+0800": 8, "+0900": 9}


def location(adm4):
    base = PLACES.get(adm4)
    return None if base is None else {"adm4": adm4, **base}


def weather(adm4, date, codes, temps=None, stale=False):
    """A /api/weather body for one place and day. codes: 8 BMKG codes, one per 3-hour forecast,
    starting at 01:00 local time (BMKG's usual grid), or None for a missing forecast."""
    loc = location(adm4)
    tz = dt.timezone(dt.timedelta(hours=OFFSET[loc["location_timezone"]]))
    day = dt.date.fromisoformat(date)
    forecasts = []
    for n, code in enumerate(codes):
        if code is None:
            continue
        local = dt.datetime.combine(day, dt.time(1 + 3 * n), tzinfo=tz)
        en, idn = CONDITIONS[code]
        forecasts.append({"valid_at_utc": local.astimezone(dt.timezone.utc).isoformat(),
                          "valid_at_local": local.isoformat(),
                          "temperature_c": (temps or [25, 25, 27, 30, 32, 29, 27, 26])[n], "humidity_pct": 80,
                          "precipitation_raw": 0.0, "weather_code": code,
                          "weather_description_en": en, "weather_description_id": idn})
    supported = loc["is_jabodetabek"] and loc["has_transport_reference"]
    return {"source": "BMKG", "source_url": "https://data.bmkg.go.id/prakiraan-cuaca/", "location": loc,
            "status": "ok" if forecasts else "no_forecast", "forecasts": forecasts,
            "refresh_status": "not_needed", "is_stale": stale, "is_historical": False, "data_kind": "forecast",
            "transport": {"route_reference_available": True, "ridership_endpoint": "/api/ridership",
                          "scope": "daily_network", "estimate_status": "experimental"} if supported else None}


def item(adm4, date, codes, **kw):
    """One entry of the list the page sends to /advice."""
    return {"adm4": adm4, "status_code": 200, "body": weather(adm4, date, codes, **kw)}


SUNNY = ["0", "0", "0", "0", "1", "0", "0", "0"]
MIXED_HEAVY = ["3", "0", "0", "0", "1", "63", "61", "3"]     # sunny morning, heavy rain from 16:00
MIXED_RAIN = ["3", "0", "0", "1", "1", "60", "60", "3"]
