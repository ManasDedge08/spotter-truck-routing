# Roadwise

Compare three truck routes by the weather expected **when the truck reaches each checkpoint**. Roadwise shows the trade-off between miles in adverse conditions and time on the road.

## Try it

Live at **https://roadwise-truck-routing.onrender.com**. It runs on Render's free tier, which sleeps when idle, so the first load after a quiet spell can take up to a minute.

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

- **Route options.** The browser geocodes with Nominatim and falls back to Photon. Valhalla uses a truck profile with a 35,000 lb vehicle plus cargo. If there are too few alternatives, the planner tries intermediate waypoints and filters duplicate, overlapping or excessive detours. Some trips have fewer than three viable options. Roadwise shows that explicitly.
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
- **Light and dark themes.** The page follows the system setting until the header button picks one, and remembers that choice. Colours are CSS variables in `index.css`; the map reads the same variables, swaps to a dark basemap tinted to the page, lifts the route colours so they read on dark, and fades calm weather so storms stand out.
- **Who fetches what.** The free geocoders and Open-Meteo limit requests per IP address, and Render's free tier shares outgoing IPs with other apps, so from the server they refused us. The visitor's browser therefore looks up places and forecasts, and Django does everything else:
  1. The browser geocodes origin and destination and posts the coordinates to `/api/plan`.
  2. Django finds the routes, picks the forecast locations and answers with the exact Open-Meteo URLs to fetch.
  3. The browser fetches them and posts the trip again with the raw responses. Django validates units, times and every value, then samples, scores and ranks. Routes are cached for 30 minutes, so the second request does not route again. The token names the forecast locations, so forecasts are never applied to a different set of places.
- Nearby points share forecast cells, starting at 0.05° and coarsening up to 1° to stay within 150 locations per plan. This trades local precision for coverage on long trips. Provider quotas and forecast horizon can still limit results.
- Trips beyond the public truck server's 1,495 km straight-line cutoff use **OSRM car routing** and display a warning. These alternatives do not check truck restrictions. ETAs exclude stops, legal driving breaks and real-time traffic. This is a comparison tool, not turn-by-turn navigation or a dispatch clearance.
- Live searches send locations to external providers. The labeled example uses illustrative paths and a simulated storm through the same planner. It never replaces a live API result.

### API and deployment

`POST /api/plan` accepts JSON with `origin` and `destination` as `{lat, lon, label}`, `departure` (ISO 8601 with offset, up to seven days ahead), `load_lb` (0–120,000) and `interval_mi` (10, 25 or 50). Without `forecasts` it returns `{"weather_urls": [...], "weather_token": "..."}`; with `forecasts` (the Open-Meteo responses, in the same order) and the same `weather_token` it returns routes, a recommendation and the hourly grid. Invalid requests return 400. Provider failures return 502. `GET /api/example` returns the simulation. `GET /api/health` checks readiness without calling providers.

[render.yaml](render.yaml) defines one free web service. Gunicorn runs one worker with four threads so the route cache is shared. WhiteNoise serves the built React app. For other hosts set `DJANGO_DEBUG=0`, a private `DJANGO_SECRET_KEY` and comma-separated `DJANGO_ALLOWED_HOSTS`. Provider endpoints are configurable in [settings.py](backend/config/settings.py).

Data and services come from [OpenStreetMap](https://www.openstreetmap.org/copyright), [Nominatim](https://nominatim.org/), [Photon](https://photon.komoot.io/), [Valhalla](https://valhalla.github.io/valhalla/), [OSRM](https://project-osrm.org/), [Open-Meteo](https://open-meteo.com/), [OpenFreeMap](https://openfreemap.org/) and [OpenMapTiles](https://openmaptiles.org/).
