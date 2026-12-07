# TEDUH — complete backend handoff for Elva

This ZIP replaces the separate old weather-backend and prediction-only handoffs. It includes the reusable nationwide weather/location backend, static route lookup and refitted daily ridership model. The UI is still Elva's work. Do not run the schema files or create another database.

## 1. What to send and what stays private

Send this entire ZIP to Elva. It contains no database connection strings, raw data or MongoDB passwords. Supply an authorized Neon connection separately through your agreed private credential-sharing method. A dedicated app account is preferable to sharing the database owner account; a read-only account suffices until refresh is enabled.

Neon hosts `apan5400-teduh`; Elva's computer connects directly to it. Mita's Mac does not need to be running. Elva's local Flask process must run for her local UI to work; a public demo URL would require separate Flask hosting, which this package does not deploy.

Elva does not need the ~1.419 GB cleaned BMKG CSV, training notebooks, modeling CSVs, MongoDB login or sklearn to serve predictions. Retain those in the class submission/evidence on Mita's side.

## 2. First run in PyCharm

1. Extract the full ZIP into a new folder and open it in PyCharm. Use a virtual environment. The model's inference code uses only the Python standard library; the API dependencies are in requirements.txt.
2. In its terminal, run `python -m pip install -r requirements.txt`.
3. Copy `.env.example` to `.env`, insert the authorized PostgreSQL URL as `DATABASE_URL` privately. Use a Neon pooled URL for app traffic. Environment variables override .env.local, which overrides .env. Preserve any existing environment values in her project.
4. Keep `TEDUH_REFRESH_WEATHER=false` during read-only development/testing. Later, use true for on-demand BMKG freshness after testing the database role's refresh privileges. Do not needlessly launch the nationwide collector.
5. Run `python app.py` and open `http://127.0.0.1:5000/api/health`.
6. `/api/health` checks model/process only. `/api/ready` actually checks the database. Run the smoke test below before calling the integration ready.

## 3. Integrate into Elva's existing Flask UI

Copy `teduh_backend/` into her project and install/merge requirements without replacing her existing app. In her app factory, after creating/configuring app:

```python
from pathlib import Path
from teduh_backend import configure_backend

# Keep app's existing routes/config and any private TEDUH_DATABASE_URL setting.
configure_backend(app, env_dir=Path(__file__).resolve().parent)
```

Register ONCE at startup. Do not register the old teduh_api.py blueprint alongside this one; the /api URLs would conflict. No model.fit(), CSV load, or training job belongs in a route handler.

The copied package loads its coefficient JSON once per worker. Dates are cached, so locations with the same selected date reuse daily transport predictions. New dates require a few arithmetic operations, not model retraining. No network is needed for `/api/ridership` without the optional location filter.

## 4. Endpoint contract

- `GET /api/locations?q=Melawai&limit=20&offset=0`: nationwide village catalog. Save the returned ADM4 ID, not just its name. Show village + district + city + province. Page using next_offset. Debounce typing by about 300 ms and cancel/ignore outdated search responses; do not download all 82,557 locations at once.
- `GET /api/weather?adm4=31.74.07.1001&date=2026-12-05&from=09:00&until=18:00`: weather for that exact location and local window. Times use each place's WIB/WITA/WIT, not the developer laptop's timezone. Equal from/until means a full day; an earlier until crosses midnight. Explicit timezone-aware start/end is also supported. Up to seven days can be requested; data may cover fewer.
- `GET /api/ridership?date=2026-12-05`: four Jakarta-reported daily mode/network estimates. Optionally add `adm4=...` to suppress transport outside the supported Jabodetabek/route-reference area. A mode appearing in this response does not prove a usable route at that place. Model numbers are not hourly, stop-level or route-level occupancy.
- `GET /api/routes?origin_adm4=31.74.07.1001&destination_adm4=31.73.03.1008`: static routes whose district coverage intersects both selected districts. This example returns the Blok M–Kota reference when present. It does NOT check direction, exact stops, transfers, service calendar, travel time or live operations. Say "route to consider", not "verified best route". No direct match does not prove no journey exists.
- `GET /api/health`: model loaded/process alive. `GET /api/ready`: database accessible too.

Kebayoran Baru is a district; the weather API needs a village ADM4 or a location mapped to one. Melawai is an explicit example/proxy, not the whole district. Kota Tua landmark is represented by Pinangsia in this test; production UI needs an explicit landmark mapping. Do not use approximate text matching to silently change locations.

For two or more places, request weather per selected place and ridership once per date. Limit weather concurrency to 2–3 requests. Keep weather cards independent of transport availability. Route ID and demand source are different: the TransJakarta card is a network total, not Route 1 passengers.

## 5. Display and failure rules

- Preserve BMKG source attribution/source_url. Forecasts, including archived historical selections, are forecasts, not observations.
- Historical lookup uses issues available by the selected window start. Current/future lookup uses now. The latest applicable single issue is selected per location so shifted forecast grids from different issues are not mixed. This is an intentional refinement of the old backend. If the newest issue contains a gap, leave it explicit; do not silently fill with an older issuance.
- `temperature_c` is Celsius and `humidity_pct` is percent. `precipitation_raw` accumulation semantics and `wind_speed_raw` units are NOT confirmed here. Do not sum precipitation into a daily mm total or turn it into flood claims. Use the supplied weather condition descriptions/codes for rain advice.
- `status=no_forecast` means show unavailable for that time/location. `status=unavailable`, missing modes or HTTP 503 must not become zero passengers, zero rain or "Usual". A 404 means unknown ADM4; 400 means invalid input.
- `is_stale`/`refresh_status=source_unavailable`: disclose cached/stale forecast status. Do not claim a successful live refresh when the source failed.
- Weather outside Jabodetabek remains available. Hide unsupported transport recommendations without hiding weather.
- Show "Expected daily network demand" and "Experimental estimate" where estimate_status=experimental. Every current saved mode is experimental based on the final-test evidence. The labels are approximate error-aware bands, not vehicle occupancy probabilities.
- Percentages are calendar-model estimates relative to a recent same-weekday median; they are not an estimated effect of rain. Model features are weekday, linear date trend and annual sin/cos seasonality. No weather input is used by the selected ridership model.
- Do not say "rain will make MRT 10% busier", "this bus is full", "no flooding", "dry everywhere", "fastest/safest route" or recommend driving based solely on rain. Connect weather and verified route availability into cautious travel suggestions.

## 6. Model provenance and final results

Model file: teduh_backend/teduh_ridership_model.json (4,018 bytes). Source snapshot: 3,876 daily mode/date rows, 474,372 bytes. Final serving fit uses all eligible records through 2026-09-30: MRT 969, TransJakarta 969, KRL 948 (21 flagged/imputed excluded), LRT 969. No held-out final-test records were used to tune the already-selected evaluation model.

Final test: 2026-08-02 through 2026-09-30, 60 days per mode. RMSE passengers:

| Mode | Calendar OLS | Weekday baseline | OLS improvement |
|---|---:|---:|---:|
| MRT | 25,956.23 | 23,533.65 | -10.29% |
| TransJakarta | 118,012.69 | 113,416.55 | -4.05% |
| KRL | 81,308.58 | 70,851.13 | -14.76% |
| LRT | 3,235.50 | 3,458.16 | +6.44% |

OLS did NOT establish general improvement over baseline. TransJakarta OLS did improve MAE, despite worse RMSE. LRT OLS R² is -0.208, so it remains weak. Retain the selected OLS as an experimental project model; do not present it as a proven winner or silently swap models based on this held-out test. Performance evidence is in evidence/.

The refitted serving model differs from the frozen model scored on the final test. Its performance has not been independently measured after refitting. Demand bands use 180 retrospective out-of-fold errors per mode (where eligible), with a 5% floor and 80th percentile scaled-error benchmark; they are not formal confidence intervals.

The serving window is provisionally 1–92 days after 2026-09-30, ending 2026-12-31. This supports the December demo, but 92-day accuracy has not been validated: the final held-out horizon was 60 days. Outside this date range, the predictor explicitly returns unavailable. A quarterly refresh is our planned maintenance policy, not a verified source publication schedule. New data/retraining must deliberately refresh the file and version, not happen on user clicks.

## 7. Speed and pre-demo checks

Mita's measured local prediction median: ~0.009 ms; p95 ~0.018 ms; loading + first prediction ~0.114 ms. These do not include HTTP/weather/Neon/frontend. Actual page timing must be measured on Elva's computer/network. Connection query/lock timeouts are applied inside a transaction for Neon pool compatibility. Location searches cache for 10 minutes; weather responses for 2 minutes; static routes for 30 minutes; daily transport results cache per date. Cache is bounded and per process, not shared across workers. No full nationwide scan/CSV load should occur in a page request.

Run `python smoke_test.py` offline first (checks model/Flask validation). To test your private Neon configuration read-only, run `python smoke_test.py --database`. It disables live refresh and checks exact-location/time bounds plus successful empty/invalid states. It does not print credentials or write to PostgreSQL. Then test the actual UI in a fresh session and time it. `/api/ready` may have a Neon cold-start delay; preflight before presenting.

For live forecast freshness, switch TEDUH_REFRESH_WEATHER=true and test one selected location after verifying write permissions; the read-only smoke test deliberately does not exercise this. The inherited original Keshia transformed_rows() remains unchanged and refresh writes only selected-location forecast issues/slots, not a national refresh.

## 8. Folder map

- app.py: standalone backend runner; no UI included.
- teduh_backend/: importable weather, locations, routes, and saved OLS prediction endpoints.
- .env.example: empty private configuration template. .gitignore excludes actual secrets.
- requirements.txt: runtime packages only; no sklearn/pandas/MongoDB needed to serve.
- smoke_test.py: checks without retraining; optional read-only Neon tests.
- AGENT_HANDOFF.md: development instructions and boundaries for Elva's agent.
- evidence/: final metrics, measured latency, exact export parity and example model response.
- reference/: SQL design/migration files for understanding only. DO NOT RUN against existing production.
- test_evidence.json and MANIFEST.json: package verification and exact file sizes/checksums.

No frontend, cloud deployment, credential transfer or paid plan change has been performed. Keep private connection strings server-side. Mita's Mac is not part of Elva's runtime.
