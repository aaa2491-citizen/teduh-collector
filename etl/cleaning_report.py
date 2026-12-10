"""Cleaning report: every number for the cleaning slide, computed from the real data.

Run it in the notebook where you already have the raw MongoDB documents loaded:

    from cleaning_report import cleaning_report
    report = cleaning_report(om_docs, nasa_docs, ridership_raw)

    om_docs       = list(db.raw_open_meteo.find())
    nasa_docs     = list(db.raw_nasa_power.find())
    ridership_raw = the list of ridership records you already pass to transform_ridership()

It only reads data and calls your existing transform_* functions; it changes nothing.
Every printed number is measured, so it can go straight onto the slide.
"""
import pandas as pd

from clean_nasa import transform_nasa
from clean_openmeteo import transform_openmeteo
from clean_ridership import RENAME as RIDERSHIP_RENAME, transform_ridership


def _section(title):
    print(f"\n=== {title} ===")


def _openmeteo(om_docs):
    _section("Open-Meteo (hourly forecasts issued a day ahead)")
    usable = [d for d in om_docs
              if isinstance((d.get("payload") or {}).get("hourly"), dict)
              and "time" in d["payload"]["hourly"]]
    raw_hours = sum(len(d["payload"]["hourly"]["time"]) for d in usable)
    # Open-Meteo states the time zone of its timestamps in each response.
    # 'GMT' would mean each "day" runs 07:00-07:00 Jakarta time.
    zones = sorted({str((d.get("payload") or {}).get("timezone")) for d in usable})

    hourly, location, complete, stats = transform_openmeteo(om_docs)
    full_point_days = int((location["rainfall_hours"] == 24).sum())
    all_days = location["date"].nunique()

    out = {
        "documents": len(om_docs),
        "documents_with_hourly_data": len(usable),
        "timestamp_time_zones": zones,
        "raw_point_hours": raw_hours,
        "duplicate_point_hours_removed": stats["duplicate_location_hours"],
        "point_days": len(location),
        "point_days_with_all_24_hours": full_point_days,
        "days_seen": int(all_days),
        "complete_days_kept": len(complete),
        "days_excluded_incomplete": int(all_days - len(complete)),
        "kept_from": str(complete["date"].min().date()) if len(complete) else None,
        "kept_to": str(complete["date"].max().date()) if len(complete) else None,
    }
    for k, v in out.items():
        print(f"{k:32} {v}")
    return out, complete


def _nasa(nasa_docs):
    _section("NASA POWER (observed daily weather)")
    fill_hits = 0
    for d in nasa_docs:
        params = (((d.get("payload") or {}).get("properties") or {}).get("parameter")) or {}
        fill = d.get("fill_value", -999)
        for series in params.values():
            if isinstance(series, dict):
                fill_hits += sum(1 for v in series.values() if v == fill)

    all_data, complete, stats = transform_nasa(nasa_docs)
    days_seen = all_data["date"].nunique()
    out = {
        "documents": len(nasa_docs),
        "fill_values_set_to_missing": fill_hits,
        "duplicate_point_days_removed": stats["duplicate_location_dates"],
        "invalid_temperature_rows_reported": stats["invalid_temperature_records"],
        "point_days": len(all_data),
        "days_seen": int(days_seen),
        "complete_days_kept": len(complete),
        "days_excluded_incomplete": int(days_seen - len(complete)),
    }
    for k, v in out.items():
        print(f"{k:36} {v}")
    return out


def _ridership(ridership_raw, weather_city):
    _section("Satu Data Jakarta ridership")
    raw = pd.DataFrame(ridership_raw).rename(columns=RIDERSHIP_RENAME)
    raw["transport_mode"] = raw["transport_mode"].astype("string").str.strip().str.lower()
    raw["date"] = pd.to_datetime(raw["date"], format="%Y-%m-%d", errors="coerce")
    valid = raw.dropna(subset=["date", "transport_mode"])

    # Rows that share a date and mode are summed later; count them before that happens.
    repeats = valid[valid.duplicated(["date", "transport_mode"], keep=False)]
    exact_copies = int(valid.duplicated(["date", "transport_mode", "daily_passengers"]).sum())

    joined, harmonized, model_ready = transform_ridership(ridership_raw, weather_city)
    lost = valid[~valid["date"].isin(joined["date"])]
    flagged = harmonized["anomaly_flag"]
    imputed = harmonized["was_imputed"]

    out = {
        "raw_rows": len(raw),
        "rows_with_bad_date_or_mode": len(raw) - len(valid),
        "rows_sharing_a_date_and_mode": len(repeats),
        "exact_duplicate_rows": exact_copies,
        "rows_lost_in_weather_join": len(lost),
        "dates_lost_in_weather_join": int(lost["date"].nunique()),
        "modes_before": sorted(valid["transport_mode"].unique().tolist()),
        "modes_after": sorted(harmonized["transport_mode"].unique().tolist()),
        "network_days_after_harmonizing": len(harmonized),
        "rows_imputed": int(imputed.sum()),
        # A zero is imputed only if both same-weekday neighbours survived the weather join.
        "zero_rows_left_in_data": int((harmonized["daily_passengers"] == 0).sum()),
        "rows_flagged_anomaly": int(flagged.sum()),
        "model_ready_rows_today": len(model_ready),
        "model_ready_rows_if_flags_excluded": int((~flagged).sum()),
    }
    for k, v in out.items():
        print(f"{k:36} {v}")

    print("\nFirst and last date per raw mode (checks when Mikrotrans starts):")
    print(valid.groupby("transport_mode")["date"].agg(["min", "max", "count"]).to_string())

    krl_dec = repeats[repeats["transport_mode"].str.contains("krl")
                      & repeats["date"].between("2025-12-13", "2025-12-31")]
    print(f"\nKRL rows sharing a date, 13-31 Dec 2025: {len(krl_dec)}"
          "  (if > 0, the 'doubling' is repeated source rows being summed)")

    if imputed.any():
        print("\nImputed rows (a real example for the slide):")
        print(harmonized.loc[imputed, ["date", "transport_mode", "passengers_original",
                                       "daily_passengers"]].to_string(index=False))
    if len(lost):
        print(f"\nDates lost in the join run from {lost['date'].min().date()} "
              f"to {lost['date'].max().date()}")

    zeros = harmonized[harmonized["daily_passengers"] == 0]
    if len(zeros):
        print("\nZero-passenger rows still in the data, by mode (are they real closures?):")
        print(zeros.groupby("transport_mode")["date"].agg(["count", "min", "max"]).to_string())
        print("Dates with a zero (first 40):",
              sorted(zeros["date"].dt.strftime("%Y-%m-%d").unique().tolist())[:40])

    if flagged.any():
        f = harmonized[flagged]
        print("\nFlagged anomaly rows, by mode:")
        print(f.groupby("transport_mode")["date"].agg(["count", "min", "max"]).to_string())

    print("\nMissing values left in model-ready data, by column:")
    nulls = model_ready.isna().sum()
    print(nulls[nulls > 0].to_string() if (nulls > 0).any() else "none")
    return out


def cleaning_report(om_docs, nasa_docs, ridership_raw):
    """Print and return every count for the cleaning slide."""
    om, weather_city = _openmeteo(om_docs)
    nasa = _nasa(nasa_docs)
    ridership = _ridership(ridership_raw, weather_city)
    return {"open_meteo": om, "nasa_power": nasa, "ridership": ridership}
