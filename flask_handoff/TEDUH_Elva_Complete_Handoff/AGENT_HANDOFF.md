# Context for Elva's development agent

Read README_START_HERE.md and inspect the existing Flask/UI before editing. This is an integration handoff, not authorization to replace the UI or migrate a database.

## Existing architecture

Neon database apan5400-teduh holds nationwide normalized BMKG forecasts, historical datasets, and static transit/PPID references. Existing public.bmkg_forecasts_clean retains the 32 cleaned fields. Nationwide picker uses teduh.locations -> districts -> cities -> provinces, never a Jabodetabek modeling view. Static route coverage uses route_districts/transit_routes. No schema creation/import is required for this handoff.

configure_backend(app, env_dir=...) registers the tested /api/locations, /api/weather, /api/ridership, /api/routes, /api/health and /api/ready endpoints. Use these instead of duplicate implementations or old standalone handoff files. Keep app's existing config and UI routes.

The calendar-only OLS artifact is data-only JSON and standard-library inference, not an sklearn pickle. Load once, never fit per request. No training notebooks, MongoDB, CSV or sklearn dependency is needed in the frontend runtime. No credentials are included. Obtain authorization/connection separately; never print a URL or put secrets in JavaScript, chat, screenshots or version control. .env.example is blank deliberately.

## Preserve the project meaning

TEDUH gives weather-aware commuter suggestions. Location/time drive weather and available route references. Daily model estimates add network demand context; they do not respond to hourly selection, prove route crowding, or measure weather causation.

All four current OLS estimates have estimate_status=experimental following final evaluation. Baseline won RMSE for MRT, TJ and KRL; LRT improved RMSE but had negative R². Do not present OLS as proven superior. Model is retained by project choice; do not silently tune/switch based on final-test outcomes. Keep cutoff/version/scope available and label limited reliability.

Only use weather condition descriptions/codes for initial rain advice. precipitation_raw accumulation semantics and wind_speed_raw units are unresolved. No summed daily rainfall, quantitative flood claims, safety/fastest-route claims or invented numbers. Missing data must remain missing, not become Usual/zero.

The district-coverage /routes endpoint is not an itinerary planner. Do not promise actual service, direction, travel times, capacity or transfers without additional verified data and logic. Landmark/district inputs must be mapped explicitly to ADM4; weather is village-level.

## Integration steps

1. Run offline smoke tests; configure private Neon connection and run read-only database tests.
2. Register one backend blueprint at app startup. Use relative/project-root paths on Elva's own machine.
3. Connect the searchable nationwide location picker with paging and ~300 ms debounce. Retain ADM4 and timezone, display full administrative label.
4. Fetch weather for each selected location/window. Fetch ridership once for the selected daily date, and verify geographic applicability separately. For overnight/multiday choices, show demand per date or explicitly scope to the departure date; do not pretend one daily estimate covers each hour.
5. Fetch route references only when origin/destination are resolved. Show specific names as candidates, not guaranteed journeys.
6. Make UI error states work: 400, 404, 503, no_forecast, unsupported transport, stale/source_unavailable and out-of-serving-window date.
7. Add forecast attribution and short model scope/reliability disclosure. Avoid infrastructure detail in normal user-facing flow.
8. Verify actual response times and model/weather values for one Jakarta trip and a weather-only place outside Jabodetabek. No location choice should retrain the model.
9. If live refresh is enabled, confirm selected-location write permissions and test one refresh deliberately. Never start the collector as part of a request.

Do not install Neon services, create auth, upgrade billing, deploy publicly, run reference SQL or send messages to teammates as part of this integration unless explicitly requested. Preserve private configuration and existing project files.

## Expected output to Mita and Elva

List files changed, tests run/results, remaining limitations, exact model version and training cutoff. State whether live BMKG refresh was actually tested or only read-only archive retrieval. Do not equate /health passing with database readiness or a finished UI.
