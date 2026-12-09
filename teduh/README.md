# TEDUH: weather-aware commute suggestions

Pick a day, a time and up to 5 places anywhere in Indonesia. TEDUH shows the BMKG forecast for
each place, the best time to go out, and, in Jakarta and nearby, whether trains and buses look
busier than usual.

## Files

| File | What it does |
|---|---|
| `app.py` | Starts the app: the home page, and `/advice` |
| `advice.py` | **Our rules.** Turns weather and ridership data into the headline, tips and cards |
| `teduh_backend/` | Mita's backend, **unchanged**. Serves the data at `/api/...` |
| `templates/home.html` | The page (the three choices, cards, transport section) |
| `static/` | Colours, fonts |
| `tests/` | Tests for `advice.py` with made-up data (no database needed) |
| `check_conditions.py` | Read-only check that our rain rules understand every BMKG description |
| `locate.py` | "Use my location": finds the village nearest to the device |

How a page load works:
1. The page asks Mita's backend: `/api/weather` for each place (at most 3 at a time) and
   `/api/ridership` once for the date. The place search uses `/api/locations`.
2. The page sends those answers to our `/advice`, which runs `advice.py`.
3. `/advice` returns the headline, tips and cards, and the page draws them.

## First run

```bash
cd teduh
python3 -m venv venv
source venv/bin/activate              # Windows: venv\Scripts\activate
python -m pip install -r requirements.txt
cp .env.example .env                  # then paste Mita's link after DATABASE_URL=  (keep it private)
python -m unittest discover tests     # 11 tests, no database needed
python check_conditions.py            # read-only; should end with "All good."
python app.py                         # open http://127.0.0.1:5000
```

Keep `TEDUH_REFRESH_WEATHER=false` in `.env` until Mita says live refresh is ready.
Never commit `.env` or paste the link into chat or screenshots (`.gitignore` already skips it).

## Display rules (agreed with the backend team)

- **Rain advice uses BMKG's descriptions** ("Light Rain", "Heavy Rain", "Thunderstorm"), never summed
  rainfall numbers; their meaning isn't confirmed yet.
- **"Heavy rain: watch for flooding"** appears only when BMKG itself forecasts heavy rain or a thunderstorm.
  It is a caution, not a flood prediction.
- **Missing data stays missing**: shown as "no forecast" / "Unavailable", never as no rain, zero or "Usual".
- **Trains and buses** are *experimental daily network-demand estimates*: one number per network per day,
  compared with the same weekday in past data. Not live or hourly crowding; the model doesn't use weather.
  Estimates stop after 31 December 2026 (the model's serving window).
- **The transport chip reports, it doesn't recommend:** "KRL busier than usual" when the model labels a
  network "Busier", "Trains and buses quieter than usual" when all are "Quieter", otherwise "Trains and
  buses as busy as usual". The user decides how to travel. No chip when the estimate is unavailable.
- Outside Jakarta and nearby, weather still shows; the transport section says "Coming soon".

## Time

- Times are local to each place: WIB (UTC+7), WITA (UTC+8), WIT (UTC+9), from the backend.
- One picked time uses the nearest BMKG forecast (08:00 uses 07:00, 09:30 uses 10:00). A time range
  checks every forecast whose 3-hour block overlaps it (10:35-12:35 checks 09:00 and 12:00), so rain
  already falling when you leave is never missed.
- With a time range, the headline says when rain starts inside it ("Rain at Cawang from 13:00"),
  never the range itself, and the best time to go out stays inside the range when it can.
- For today, times that have passed are greyed out and never suggested.

## "Use my location"

- A switch at the top. On: the browser asks permission, and the village nearest to the device becomes place 1
  (marked "Your location"). Off: that place is removed. The choice is remembered on that device.
- Our own read-only `/nearest` endpoint does the lookup (the backend has none). It reads every village's
  coordinates from `teduh.locations` once, the first time it's used (may take a few seconds), then works
  from memory. Coordinates are sent in the request body, so they never appear in the address or the log,
  and they are not stored.
- More than 25 km from any village (e.g. in New York) -> "we can't use your location"; the switch turns off.
