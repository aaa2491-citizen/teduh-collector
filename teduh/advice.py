"""TEDUH advice: turns the backend's weather and ridership data into short, plain advice.

This file has no database and no web code. It takes the JSON that Mita's /api/weather and
/api/ridership endpoints return and decides what the page says. Keeping it separate means
you can test it with made-up data (see tests/test_advice.py).

Display rules agreed with the backend team (see README_START_HERE.md in the handoff):
  * Rain advice comes from BMKG's own condition descriptions ("Light Rain", "Heavy Rain"),
    never from adding up precipitation numbers (their meaning is not confirmed).
  * Missing data stays missing: it is never shown as "no rain", zero, or "Usual".
  * Train/bus numbers are experimental daily network estimates, not live or hourly crowding,
    and the model does not use weather.
"""
import datetime as dt

DAY_HOURS = (6, 22)       # "best time to go out" is only suggested between these hours
SUN_HOURS = (6, 18)       # a clear forecast starting in these hours counts as "sunny"
MAX_PLACES = 5

# BMKG weather codes. The descriptions are checked too, in case a code is missing.
HEAVY_CODES = {"63", "65", "95", "97"}          # heavy rain, thunderstorm
RAIN_CODES = {"60", "61", "80", "81", "82"}     # light rain, rain, showers
CLEAR_CODES = {"0", "1", "2", "100", "101", "102"}   # clear skies (Cerah), partly cloudy (Cerah Berawan)
CLOUD_CODES = {"3", "4", "5", "10", "45", "103", "104"}   # mostly cloudy (Berawan), overcast, haze, smoke, fog

HEAVY_WORDS = ("heavy", "lebat", "thunder", "petir", "storm")
RAIN_WORDS = ("rain", "hujan", "shower", "drizzle", "gerimis")
CLOUD_WORDS = ("mostly cloudy", "overcast", "berawan tebal", "haze", "kabur", "fog", "kabut", "smoke", "asap")
CLEAR_WORDS = ("clear", "sunny", "cerah", "partly")

TZ_NAMES = {"+0700": "WIB", "+0800": "WITA", "+0900": "WIT",
            "Asia/Jakarta": "WIB", "Asia/Pontianak": "WIB", "Asia/Makassar": "WITA", "Asia/Jayapura": "WIT"}
UTC_OFFSET = {"WIB": 7, "WITA": 8, "WIT": 9}

MODE_ICONS = {"mrt": "MRT", "transjakarta_network": "TransJakarta", "krl": "KRL", "lrt": "LRT"}


# ---------------------------------------------------------------- small helpers
def join_names(names):
    """['A'] -> 'A'; ['A','B'] -> 'A and B'; ['A','B','C'] -> 'A, B and C'."""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def parse_clock(value):
    """'09:30' -> 570 minutes after midnight; anything else -> None."""
    try:
        hh, mm = str(value).split(":")
        m = int(hh) * 60 + int(mm)
        return m if 0 <= m < 24 * 60 else None
    except (ValueError, AttributeError):
        return None


def fmt_clock(minutes):
    minutes = minutes % (24 * 60)
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def tz_name(location):
    """WIB / WITA / WIT for a place, from the backend's timezone fields."""
    for key in ("location_timezone", "timezone_iana"):
        name = TZ_NAMES.get(str(location.get(key) or ""))
        if name:
            return name
    return "WIB"


def condition_of(slot):
    """One forecast -> 'heavy', 'rain', 'clear', 'cloud' or 'unknown', from BMKG's code and description."""
    code = str(slot.get("weather_code") or "").strip()
    text = f"{slot.get('weather_description_en') or ''} {slot.get('weather_description_id') or ''}".lower()
    if code in HEAVY_CODES or any(w in text for w in HEAVY_WORDS):
        return "heavy"
    if code in RAIN_CODES or any(w in text for w in RAIN_WORDS):
        return "rain"
    if code in CLOUD_CODES or any(w in text for w in CLOUD_WORDS):
        return "cloud"
    if code in CLEAR_CODES or any(w in text for w in CLEAR_WORDS):
        return "clear"
    if "cloud" in text or "berawan" in text:
        return "cloud"
    return "unknown"          # never treated as "no rain"


def kind_of(condition, hour):
    """What the card shows for a forecast: heavy, rain, sun (clear in daylight), clear (at night), cloud, unknown."""
    if condition == "clear" and SUN_HOURS[0] <= hour < SUN_HOURS[1]:
        return "sun"
    return condition


RANK = {"heavy": 3, "rain": 2, "unknown": 1}   # how much each kind matters; dry kinds are 0
WET = ("heavy", "rain")
NO_RAIN = ("sun", "clear", "cloud")


# ---------------------------------------------------------------- one place
def place_from_weather(item, date):
    """Turn one /api/weather result into the place the page draws.

    item = {"adm4": ..., "status_code": 200, "body": <the JSON from /api/weather>}
    Errors become a place with status 'error' so its card can say so; weather for the
    other places still shows."""
    body, code = item.get("body") or {}, item.get("status_code", 200)
    loc = body.get("location") or {}
    place = {"adm4": item.get("adm4") or loc.get("adm4"),
             "name": loc.get("village") or item.get("label") or "Unknown place",
             "area": ", ".join(x for x in (loc.get("kecamatan"), loc.get("city")) if x),
             "tz": tz_name(loc) if loc else "WIB",
             "transport_supported": bool(body.get("transport")),
             "stale": bool(body.get("is_stale")) or body.get("refresh_status") == "source_unavailable",
             "slots": [], "status": "ok", "message": None}
    if code == 404:
        return {**place, "status": "error", "message": "We couldn’t find this place."}
    if code != 200:
        return {**place, "status": "error", "message": "Weather is unavailable right now. Try again shortly."}
    slots = []
    for f in body.get("forecasts") or []:
        local = dt.datetime.fromisoformat(f["valid_at_local"])
        if local.date().isoformat() != date:
            continue
        condition = condition_of(f)
        slots.append({"time": local.strftime("%H:%M"), "hour": local.hour, "minute": local.hour * 60 + local.minute,
                      "condition": condition, "kind": kind_of(condition, local.hour),
                      "label": f.get("weather_description_en") or f.get("weather_description_id") or "Unavailable",
                      "temp_c": f.get("temperature_c")})
    slots.sort(key=lambda s: s["minute"])
    gaps = [b["minute"] - a["minute"] for a, b in zip(slots, slots[1:]) if b["minute"] > a["minute"]]
    step = min(gaps) if gaps else 180            # BMKG usually forecasts every 3 hours
    for s in slots:
        s["end"] = s["minute"] + step            # each forecast covers until the next one
    temps = [s["temp_c"] for s in slots if s["temp_c"] is not None]
    place.update(slots=slots, temp_max_c=max(temps) if temps else None)
    if not slots:
        place.update(status="no_forecast", message="No recent forecast for this place yet. Try again later.")
    return place


def nearest(slots, minutes, tie="later"):
    """The forecast time closest to a clock time: 08:00 -> 07:00, 09:30 -> 10:00 (when BMKG
    forecasts at 07:00 and 10:00). On an exact tie we take the later one, or the earlier one."""
    sign = -1 if tie == "later" else 1
    return min(slots, key=lambda s: (abs(s["minute"] - minutes), sign * s["minute"]))["minute"]


def mark_slots(place, rng, now_minutes):
    """Flag each forecast as past / now / chosen (counts for the time the user picked).

    One time (e.g. 09:30): the nearest forecast (09:30 -> 10:00).
    A range (e.g. 10:35-12:35): every forecast whose 3-hour block overlaps it
    (09:00 covers 09:00-12:00, so it counts), so rain at the start is never missed."""
    slots = place["slots"]
    single = rng["single"] and slots and nearest(slots, rng["start_min"]) if rng else None
    for s in slots:
        s["past"] = now_minutes is not None and s["end"] <= now_minutes
        s["now"] = now_minutes is not None and s["minute"] <= now_minutes < s["end"]
        if not rng:
            s["chosen"] = False
        elif rng["single"]:
            s["chosen"] = s["minute"] == single
        else:
            s["chosen"] = s["minute"] < rng["end_min"] and s["end"] > rng["start_min"]


def look_at(place, rng):
    """The forecast that matters most for this place: the worst one in the chosen range,
    or in the rest of the day. If the rain has already started, say when it ends."""
    slots = place["slots"]
    if not slots:
        return {"sky": "none", "at": None, "until": None, "sunny": False, "cloudy": False}
    pool = [s for s in slots if s["chosen"]] if rng else ([s for s in slots if not s["past"]] or slots)
    if not pool:
        return {"sky": "none", "at": None, "until": None, "sunny": False, "cloudy": False}
    worst = max(pool, key=lambda s: (RANK.get(s["kind"], 0), -s["minute"]))
    rank = RANK.get(worst["kind"], 0)
    sky = worst["kind"] if rank >= 2 else "unknown" if rank == 1 else "dry"
    until = None
    if sky in WET and not rng and worst["now"]:
        end = worst["end"]                          # follow the rain forward to the first forecast without rain
        for s in slots:
            if s["minute"] >= worst["end"] and s["minute"] == end and s["kind"] in WET:
                end = s["end"]
        until = fmt_clock(end)
    sunny = sky == "dry" and any(s["kind"] == "sun" for s in pool)
    cloudy = sky == "dry" and not sunny and any(s["kind"] == "cloud" for s in pool)   # clear nights stay "no rain"
    return {"sky": sky, "at": worst["time"] if sky in WET else None, "until": until, "sunny": sunny, "cloudy": cloudy}


def story_of(place):
    """'Sunny until 16:00, then heavy rain until 22:00.' for days that change; None otherwise.
    Daytime only, skipping forecasts that are over."""
    day = [s for s in place["slots"] if 6 * 60 <= s["minute"] <= 20 * 60 and not s["past"]]
    parts = []
    for s in day:
        group = "wet" if s["kind"] in WET else "dry" if s["kind"] in NO_RAIN else "unknown"
        if parts and parts[-1]["group"] == group:
            p = parts[-1]
            p["end"] = s["end"]; p["heavy"] |= s["kind"] == "heavy"; p["sun"] |= s["kind"] == "sun"
            p["cloud"] |= s["kind"] == "cloud"
        else:
            parts.append({"group": group, "end": s["end"], "heavy": s["kind"] == "heavy", "sun": s["kind"] == "sun",
                          "cloud": s["kind"] == "cloud"})
    if len(parts) < 2:
        return None
    names = {"wet": lambda p: "heavy rain" if p["heavy"] else "rain",
             "dry": lambda p: "sunny" if p["sun"] else "cloudy" if p["cloud"] else "no rain",
             "unknown": lambda p: "no forecast"}
    text = ", ".join(("then " if n else "") + names[p["group"]](p) + " until " + fmt_clock(p["end"])
                     for n, p in enumerate(parts[:3]))
    first_wet = next((p["group"] == "wet" for p in parts if p["group"] != "unknown"), False)
    return {"text": text[0].upper() + text[1:] + f" {place['tz']}.",
            "mixed": any(p["group"] == "wet" for p in parts) and any(p["sun"] for p in parts),
            "wet_first": first_wet}


# ---------------------------------------------------------------- the whole trip
def no_rain_windows(places, not_before):
    """Stretches of the day when no rain is forecast at ANY chosen place, as (start, end) minutes.
    A forecast that is missing or unclear never counts as 'no rain'."""
    clear_everywhere = None
    for p in places:
        minutes = [False] * (24 * 60)
        for s in p["slots"]:
            if s["kind"] in NO_RAIN:
                for m in range(s["minute"], min(s["end"], 24 * 60)):
                    minutes[m] = True
        clear_everywhere = minutes if clear_everywhere is None else [a and b for a, b in zip(clear_everywhere, minutes)]
    lo, hi = DAY_HOURS[0] * 60, DAY_HOURS[1] * 60
    if not_before is not None:
        lo = max(lo, not_before)
    spans, start = [], None
    for m in range(lo, hi + 1):
        ok = m < hi and clear_everywhere[m]
        if ok and start is None:
            start = m
        elif not ok and start is not None:
            spans.append((start, m)); start = None
    # keep stretches of 2 hours or more ("now until ..." may be shorter, down to 1 hour)
    return [(a, b) for a, b in spans if b - a >= (60 if a == not_before else 120)]


def busy_colour(pct, threshold):
    """Green (quieter/usual) -> amber -> red (at or past the 'Busier' line) for a transport tile."""
    ratio = pct / threshold if threshold else 0
    stops = [(-0.5, (0xDC, 0xE4, 0xD1), (0x55, 0x70, 0x4C)),   # sage green
             (0.5, (0xF3, 0xE3, 0xB5), (0x8A, 0x6A, 0x1E)),    # amber
             (1.0, (0xF2, 0xCA, 0xBD), (0xA3, 0x45, 0x2E))]    # terracotta red
    ratio = max(stops[0][0], min(stops[-1][0], ratio))
    for (r0, bg0, fg0), (r1, bg1, fg1) in zip(stops, stops[1:]):
        if ratio <= r1:
            t = (ratio - r0) / (r1 - r0)
            mix = lambda c0, c1: "#" + "".join(f"{round(a + (b - a) * t):02X}" for a, b in zip(c0, c1))
            return {"bg": mix(bg0, bg1), "fg": mix(fg0, fg1)}
    return {"bg": "#F2CABD", "fg": "#A3452E"}


def transport_advice(ridership, places, date):
    """Train/bus advice from the experimental daily model. None when no place is in the covered area."""
    if not any(p["transport_supported"] for p in places):
        return None
    weekday = dt.date.fromisoformat(date).strftime("%A")
    base = {"weekday": weekday, "modes": [], "action": None, "status": "unavailable",
            "message": "Train and bus estimates are unavailable for this date."}
    if not ridership or ridership.get("status") != "ok" or not ridership.get("modes"):
        if ridership and ridership.get("message") and "window" in ridership["message"]:
            base["message"] = "Train and bus estimates only go up to 31 December."
        return base
    modes = []
    for m in ridership["modes"]:
        pct, label = m.get("expected_vs_usual_pct"), m.get("demand_label")
        if pct is None or label not in ("Busier", "Usual", "Quieter"):
            modes.append({"mode": MODE_ICONS.get(m.get("transport_mode"), m.get("display_mode")),
                          "pct": None, "label": "Unavailable", "colour": {"bg": "#ECEAE1", "fg": "#7A7268"}})
            continue
        modes.append({"mode": MODE_ICONS.get(m.get("transport_mode"), m.get("display_mode")), "pct": pct,
                      "label": label, "experimental": m.get("estimate_status") == "experimental",
                      "colour": busy_colour(pct, m.get("label_threshold_pct") or 10)})
    known = [m for m in modes if m["label"] != "Unavailable"]
    # The chip reports how busy trains and buses are expected to be; the user decides how to travel.
    # (The model is calendar-based, so it doesn't recommend a car or the train.)
    busier = [m["mode"] for m in known if m["label"] == "Busier"]
    if busier:
        note = f"{join_names(busier)} may be busier than a usual {weekday}."
        action = {"icon": busier[0], "text": f"{join_names(busier)} busier than usual", "tone": "busy"}
    elif known and all(m["label"] == "Quieter" for m in known):
        note = f"Trains and buses look quieter than a usual {weekday}."
        action = {"icon": "TransJakarta", "text": "Trains and buses quieter than usual"}
    elif known:
        note = f"Trains and buses look about as busy as a usual {weekday}."
        action = {"icon": "TransJakarta", "text": "Trains and buses as busy as usual"}
    else:
        note, action = base["message"], None
    return {**base, "status": "ok" if known else "unavailable", "modes": modes, "action": action, "message": note,
            "model_version": ridership.get("model_version"), "trained_to": ridership.get("training_data_through")}


def make_range(start, end):
    """The time range the user picked: ('08:00', '11:30') or one time, or (None, None) for all day."""
    if not start and not end:
        return None
    a, b = parse_clock(start or end), parse_clock(end or start)
    if a is None or b is None:
        raise ValueError("Use times like 08:00 or 09:30.")
    if b < a:
        raise ValueError("Pick an end time after the start time.")
    label = fmt_clock(a) if a == b else f"{fmt_clock(a)}–{fmt_clock(b)}"
    return {"start": fmt_clock(a), "end": fmt_clock(b), "start_min": a, "end_min": b, "single": a == b, "label": label}


def advise(weather_items, ridership, date, start=None, end=None, now_utc=None):
    """Everything the page shows: the places (cards) and a summary (headline, subheading, actions).

    weather_items: one /api/weather result per place, in the user's order.
    ridership: the /api/ridership JSON for the date (or None if it failed).
    now_utc: only for tests; normally the real time."""
    rng = make_range(start, end)
    places = [place_from_weather(item, date) for item in weather_items][:MAX_PLACES]
    now_utc = now_utc or dt.datetime.now(dt.timezone.utc)

    # "now" at each place, in its own time zone; only matters when the chosen day is today there
    not_befores = []
    for p in places:
        local = now_utc + dt.timedelta(hours=UTC_OFFSET[p["tz"]])
        is_today = local.date().isoformat() == date
        p_now = local.hour * 60 + local.minute if is_today else None
        if p_now is not None:
            not_befores.append(p_now)
        mark_slots(p, rng, p_now)
        p["look"] = look_at(p, rng)
        p["story"] = story_of(p) if not rng and p["look"]["sky"] != "none" else None
    not_before = max(not_befores) if not_befores else None

    zones = sorted({p["tz"] for p in places})
    tz = zones[0] if len(zones) == 1 else "local time"
    have = [p for p in places if p["look"]["sky"] != "none"]
    transit = transport_advice(ridership, places, date)
    summary = {"tz": tz, "transit": transit, "actions": [], "dry_windows": []}
    if not have:
        missing = [p for p in places if p["status"] == "error"]
        summary.update(headline="Weather is unavailable right now." if missing else "No recent forecast yet.",
                       sub="Try again shortly." if missing else
                       "We don\u2019t have an up-to-date BMKG forecast for " +
                       ("this place" if len(places) == 1 else "these places") + " on this day yet.", sky="none")
        return {"places": places, "summary": summary, "range": rng}

    heavy = [p for p in have if p["look"]["sky"] == "heavy"]
    rainy = [p for p in have if p["look"]["sky"] in WET]
    unclear = [p for p in have if p["look"]["sky"] == "unknown"]
    sunny = all(p["look"]["sunny"] for p in have)
    cloudy = all(p["look"]["cloudy"] for p in have)
    single = len(places) == 1
    at = "" if rng is None else (f" at {rng['start']}" if rng["single"] else f" from {rng['start']} to {rng['end']}")

    def names(ps):
        return join_names([p["name"] for p in ps]) if len(ps) <= 2 else f"{len(ps)} of your places"

    def rain_span(ps, kinds):
        """When the rain falls inside the chosen range: ' from 13:00' or ' from 13:00 to 15:00'.
        Never the range itself, which would read as 'it rains the whole time'."""
        starts, ends = [], []
        for p in ps:
            wet = [s for s in p["slots"] if s["chosen"] and s["kind"] in kinds]
            if not wet:
                continue
            first = wet[0]
            end = first["end"]
            for s in p["slots"]:                    # follow the rain forward to the first dry forecast
                if s["minute"] == end and s["kind"] in WET:
                    end = s["end"]
            starts.append(max(first["minute"], rng["start_min"]))
            ends.append(min(end, rng["end_min"]))
        if not starts:
            return at
        a, b = min(starts), max(ends)
        return f" from {fmt_clock(a)}" + (f" to {fmt_clock(b)}" if b < rng["end_min"] else "")

    def when(ps, kinds=WET):
        look = ps[0]["look"]
        if rng is not None and not rng["single"]:
            return rain_span(ps, kinds)
        return at or (f" until {look['until']}" if look["until"] else f" around {look['at']}" if look["at"] else "")

    dry_word = "Sunny" if sunny else "Cloudy, no rain" if cloudy else "No rain forecast"
    if heavy:
        headline = f"Heavy rain at {names(heavy)}{when(heavy, ('heavy',))}."
    elif rainy:
        headline = f"Rain at {names(rainy)}{when(rainy)}."
    elif unclear:
        headline = f"Forecast unclear at {names(unclear)}{at}."
    elif single or len(have) == 1:
        headline = dry_word + f" at {have[0]['name']}{at or ' all day'}."
    elif len(have) < len(places):          # some places failed to load: never say "all"
        headline = dry_word + f" at {names(have)}{at}."
    else:
        headline = dry_word + f" at all your places{at}."

    spans = no_rain_windows(have, not_before)
    show, outside = spans, False
    if rng is not None and not rng["single"] and rainy:
        # rain inside the chosen time: suggest the dry part of THAT time, not of the whole day
        inside = [(max(a, rng["start_min"]), min(b, rng["end_min"])) for a, b in spans]
        inside = [(a, b) for a, b in inside if b - a >= min(60, rng["end_min"] - rng["start_min"])]
        show = inside or spans
        outside = not inside
    windows = [f"now until {fmt_clock(b)}" if a == not_before else f"{fmt_clock(a)}–{fmt_clock(b)}" for a, b in show]
    where = "" if len(have) == 1 else " at any of your places" if len(have) == len(places) else f" at {names(have)}"
    suffix = f" {tz}" if tz != "local time" else " local time"
    day_lo, day_hi = DAY_HOURS[0] * 60, DAY_HOURS[1] * 60
    late = not_before is not None and not_before > day_lo
    if not_before is not None and not_before >= day_hi:
        sub = "It’s late. Check tomorrow’s forecast."
    elif spans == [(day_lo, day_hi)]:
        sub = f"No rain forecast{where} all day."
    elif late and spans == [(not_before, day_hi)]:
        sub = f"No rain forecast{where} for the rest of the day."
    elif windows and outside:
        sub = f"Rain is forecast for all of your time. No rain forecast {' or '.join(windows)}{suffix}."
    elif windows:
        sub = f"Best time to go out: {' or '.join(windows)}{suffix}, no rain forecast."
    elif late:
        sub = "Rain is forecast for the rest of today."
    else:
        sub = "Rain on and off all day."

    actions = []
    if transit and transit.get("action"):
        actions.append(transit["action"])
    if rng is not None and rainy and spans:        # the no-rain stretch closest to the chosen time
        before = [sp for sp in spans if sp[0] <= rng["start_min"]]
        actions.append({"icon": "clock", "text": f"Go before {fmt_clock(max(before)[1])}" if before
                        else f"Go after {fmt_clock(min(spans)[0])}"})
    if rainy:
        actions.append({"icon": "umbrella", "text": "Bring an umbrella"})
    if heavy:      # hedged, and only when BMKG itself forecasts heavy rain or a thunderstorm
        actions.append({"icon": "flood", "text": "Heavy rain: watch for flooding"})
    sun_ahead = rng is None and any(s["kind"] == "sun" and not s["past"] for p in have for s in p["slots"])
    if sunny or sun_ahead:
        actions.append({"icon": "sunblock", "text": "Wear sunblock"})
    if not actions:
        actions.append({"icon": "check", "text": "Good time to go out"})
    summary.update(headline=headline, sub=sub, actions=actions[:4], dry_windows=windows,
                   sky="heavy" if heavy else "rain" if rainy else "sun" if sunny else "dry")
    if transit:
        summary["transit"] = {k: v for k, v in transit.items() if k != "action"}
    return {"places": places, "summary": summary, "range": rng}
