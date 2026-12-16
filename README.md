# Roadwise

Compare three truck routes by the weather expected **when the truck reaches each checkpoint**. Roadwise shows the trade-off between miles in adverse conditions and time on the road.

## Try it

The first view is a **simulated** Chicago–Denver trip. The fastest route crosses 75 miles of Severe conditions. The recommended alternative takes about two hours longer and avoids those miles. Select Route A and click a red checkpoint to see how a 42,000 lb load changes the wind rating.

1. Enter two places or decimal latitude/longitude pairs, a local departure time, cargo weight and sampling interval. **Plan trip** requests live data. A failed request leaves the previous result labeled and visible.
2. Select a route on the map or in the comparison list. The strip under each route shows risk in driving order. Select a checkpoint or use the arrows at the bottom of the map to inspect its ETA, wind, rain, snow and risk factors.
3. Play or scrub from departure to +48 hours. The heatmap shows the corridor at one instant. The truck marker follows the selected route until arrival. Checkpoints stay rated at their own ETAs, so the recommendation stays stable as you scrub.

## Run locally

Tested with Python 3.13 and Node 24. From the repository root on macOS or Linux:

```sh
python3 -m venv backend/.venv
source backend/.venv/bin/activate
python -m pip install -r backend/requirements.txt
npm ci --prefix frontend
npm run build --prefix frontend
python backend/manage.py runserver
```

Open http://127.0.0.1:8000. For frontend development, keep Django running and run `npm run dev --prefix frontend` in another shell. Vite proxies API requests to Django. No database, migrations or API keys are needed.

### Verify

```sh
npm run lint --prefix frontend
npm test --prefix frontend
npm run build --prefix frontend
python backend/manage.py test routing
```

The tests run without external services. Build first to include the test that checks whether Django serves the JS bundle and MapLibre worker. To check live providers, plan Chicago, IL to Denver, CO an hour from now. Check the resolved cities, the number of distinct routes, the last checkpoint ETA against arrival and the weather at +48 hours.

## How a route wins

- **Route options.** Django geocodes with Nominatim and falls back to Photon when Nominatim refuses the server (it blocks many shared cloud IPs). Valhalla uses a truck profile with a 35,000 lb vehicle plus cargo. If there are too few alternatives, the planner tries intermediate waypoints and filters duplicate, overlapping or excessive detours. Some trips have fewer than three viable options. Roadwise shows that explicitly.
- **Sampling.** The planner aligns cumulative geometry distance and maneuver times with provider totals. It interpolates positions and ETAs every 10, 25 or 50 miles, including both endpoints. A sample within half a mile of the destination merges into the destination. The browser shows times in its own zone. Forecast requests use UTC.
- **Weather.** Open-Meteo provides hourly forecasts. Wind uses the nearest hourly sustained speed. Rain plus showers and snowfall use the accumulation for the hour ending at or immediately after the ETA. Missing or incomplete readings fail the request instead of being treated as calm weather.
- **Checkpoint risk.** The worst of load-adjusted wind, rain and snow wins. At shared boundaries the higher band applies, except that exactly 1 inch of rain or 3 inches of snow per hour remains Severe.

| Risk | Sustained wind (mph) | Rain (in/hr) | Snow (in/hr) |
| --- | --- | --- | --- |
| Low | <25 | <0.10 | <0.5 |
| Moderate | 25 to <35 | 0.10 to <0.25 | 0.5 to <1 |
| High | 35 to <45 | 0.25 to <0.50 | 1 to <2 |
| Severe | 45 to <55 | 0.50 to 1 | 2 to 3 |
| No Travel | ≥55 | >1 | >3 |

Above 40,000 lb, High wind becomes Severe. Above 30,000 lb, Severe wind becomes No Travel. These rules apply once to the original wind band.

Each stretch takes the worse rating of its endpoints. Average risk is the sum of miles multiplied by severity (0–4), divided by total miles. The planner first minimizes No Travel miles, then Severe miles, High miles, unrounded average risk and finally drive time. If every route crosses No Travel conditions, the app advises delaying departure.

## Implementation and limits

- React and TypeScript render the comparison. MapLibre draws route lines and checkpoints from GeoJSON. A canvas raster shades weather intensity by risk. Each plan includes 49 frames of forecast data for up to 160 corridor cells. Time changes reuse this data without a new forecast request.
- Django batches weather lookups and caches them for 30 minutes. Nearby points share cells, starting at 0.05° and coarsening up to 1° to stay within 150 locations per plan. Open-Meteo's free quota is per IP, and on shared hosting other apps spend it too, so each plan asks for as few locations as it can. This trades local precision for coverage on long trips. Provider quotas and forecast horizon can still limit results.
- Trips beyond the public truck server's 1,495 km straight-line cutoff use **OSRM car routing** and display a warning. These alternatives do not check truck restrictions. ETAs exclude stops, legal driving breaks and real-time traffic. This is a comparison tool, not turn-by-turn navigation or a dispatch clearance.
- Live searches send locations to external providers. The labeled example uses illustrative paths and a simulated storm through the same planner. It never replaces a live API result.

### API and deployment

`POST /api/plan` accepts JSON with `origin`, `destination`, `departure` (ISO 8601 with offset, up to seven days ahead), `load_lb` (0–120,000) and `interval_mi` (10, 25 or 50). It returns routes, a recommendation and the hourly grid. Invalid requests return 400. Provider failures return 502. `GET /api/example` returns the simulation. `GET /api/health` checks readiness without calling providers.

[render.yaml](render.yaml) defines one free web service. Gunicorn runs one worker with four threads so geocoding and cache state are shared. WhiteNoise serves the built React app. For other hosts set `DJANGO_DEBUG=0`, a private `DJANGO_SECRET_KEY` and comma-separated `DJANGO_ALLOWED_HOSTS`. Provider endpoints are configurable in [settings.py](backend/config/settings.py).

Data and services come from [OpenStreetMap](https://www.openstreetmap.org/copyright), [Nominatim](https://nominatim.org/), [Photon](https://photon.komoot.io/), [Valhalla](https://valhalla.github.io/valhalla/), [OSRM](https://project-osrm.org/), [Open-Meteo](https://open-meteo.com/), [OpenFreeMap](https://openfreemap.org/) and [OpenMapTiles](https://openmaptiles.org/).
