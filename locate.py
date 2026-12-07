"""'Use my location': find the village closest to the user's device.

Privacy: the browser only shares a location after the user turns the switch on and allows it.
The coordinates are used once to pick the nearest village and are never stored or logged.

Speed: the coordinates of all villages (about 82,000) are read from the database ONCE, the
first time someone uses the switch, and kept in memory. After that, finding the nearest
village is a quick calculation with no database query. The read only ever SELECTs.
"""
import math
from threading import Lock

import psycopg

MAX_KM = 25            # farther than this from every village = outside the areas we cover
_points = None
_lock = Lock()


def load_points(url):
    """All villages with coordinates, as (adm4, latitude, longitude). Read once, then cached."""
    global _points
    with _lock:
        if _points is None:
            if not url:
                raise psycopg.OperationalError("Database configuration is missing.")
            with psycopg.connect(url, connect_timeout=15) as conn:
                conn.read_only = True
                with conn.transaction():
                    conn.execute("SET LOCAL statement_timeout = 20000")
                    rows = conn.execute("""SELECT adm4, latitude, longitude FROM teduh.locations
                                           WHERE latitude IS NOT NULL AND longitude IS NOT NULL""").fetchall()
            _points = [(a, float(lat), float(lon)) for a, lat, lon in rows]
        return _points


def distance_km(lat1, lon1, lat2, lon2):
    """Distance on the Earth's surface (haversine formula)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371 * math.asin(math.sqrt(h))


def nearest(points, lat, lon):
    """The closest village to (lat, lon): {'adm4', 'distance_km', 'covered'}."""
    if not points:
        return None
    k = math.cos(math.radians(lat))          # quick flat-map distance to find the closest one
    adm4, plat, plon = min(points, key=lambda p: (p[1] - lat) ** 2 + ((p[2] - lon) * k) ** 2)
    km = distance_km(lat, lon, plat, plon)
    return {"adm4": adm4, "distance_km": round(km, 1), "covered": km <= MAX_KM}
