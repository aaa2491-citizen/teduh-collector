"""TEDUH: weather-aware commute suggestions.

How the pieces fit:
  * teduh_backend/  - Mita's backend (unchanged). It serves the data at /api/...:
        /api/locations  search any village in Indonesia
        /api/weather    BMKG forecast for one place and day
        /api/ridership  experimental daily train/bus estimates for a date
  * advice.py       - our rules that turn that data into short advice
  * this file       - the home page, plus /advice, where the page sends the data it got
                      from /api/... and gets back the headline, tips and cards.

Run:  python app.py   then open http://127.0.0.1:5000
"""
import datetime as dt
from pathlib import Path

import psycopg
from flask import Flask, jsonify, render_template, request

import locate
from advice import MAX_PLACES, advise
from teduh_backend import configure_backend

HERE = Path(__file__).resolve().parent
ATTRIBUTION = "Weather: BMKG (Badan Meteorologi, Klimatologi, dan Geofisika), data.bmkg.go.id"
DEFAULT_PLACES = ["31.74.07.1001", "31.73.03.1008"]   # Melawai and the README's example destination
DAYS_AHEAD = 3                                        # BMKG forecasts cover about 3 days

app = Flask(__name__)
configure_backend(app, env_dir=HERE)     # registers /api/... once; reads DATABASE_URL from .env


def today_wib():
    """Today's date in Jakarta (WIB, UTC+7), whatever time zone this computer is in."""
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=7)).date()


@app.get("/")
def home():
    today = today_wib()
    dates = [today + dt.timedelta(days=i) for i in range(DAYS_AHEAD)]
    chosen = [c for c in (request.args.get("places") or "").split(",") if c][:MAX_PLACES] or DEFAULT_PLACES
    picked = request.args.get("date")
    date = picked if picked in {d.isoformat() for d in dates} else today.isoformat()
    return render_template("home.html", dates=dates, today=today, date=date, chosen=chosen,
                           start=request.args.get("from", ""), end=request.args.get("to", ""),
                           max_places=MAX_PLACES, attribution=ATTRIBUTION)


@app.post("/advice")
def advice_json():
    """The page posts what it got from /api/weather (one per place) and /api/ridership.
    Body: {"date": "2026-12-08", "from": "08:00", "to": "11:30",
           "weather": [{"adm4": ..., "status_code": 200, "body": {...}}, ...],
           "ridership": {...} or null}"""
    data = request.get_json(silent=True) or {}
    weather = data.get("weather") or []
    try:
        dt.date.fromisoformat(data.get("date") or "")
    except ValueError:
        return jsonify(error="Use the date format YYYY-MM-DD."), 400
    if not weather:
        return jsonify(error="Add a place to see its weather."), 400
    try:
        result = advise(weather, data.get("ridership"), data["date"], data.get("from"), data.get("to"))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    return jsonify(result)


@app.post("/nearest")
def nearest():
    """'Use my location': body {"lat": -6.24, "lon": 106.80} -> the closest village.
    Sent as POST so the coordinates don't appear in the web address or the terminal log.
    They are used for this one lookup only and are not stored."""
    data = request.get_json(silent=True) or {}
    try:
        lat, lon = float(data["lat"]), float(data["lon"])
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        return jsonify(error="Send lat and lon as numbers."), 400
    try:
        points = locate.load_points(app.config.get("TEDUH_DATABASE_URL"))
    except psycopg.Error:
        return jsonify(status="unavailable", error="Location search is unavailable right now."), 503
    found = locate.nearest(points, lat, lon)
    if not found:
        return jsonify(status="unavailable", error="Location search is unavailable right now."), 503
    return jsonify(found)


if __name__ == "__main__":
    app.run(debug=True)
