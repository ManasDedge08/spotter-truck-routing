export type RiskName = 'Low' | 'Moderate' | 'High' | 'Severe' | 'No Travel'

export interface Checkpoint {
  mile: number
  lat: number
  lon: number
  eta: string
  wind_mph: number
  gust_mph: number
  rain_in_hr: number
  snow_in_hr: number
  level: number
  risk: RiskName
  reasons: string[]
}

export interface RouteSummary {
  miles_by_level: Record<RiskName, number>
  no_travel_miles: number
  severe_miles: number
  high_miles: number
  avg_risk: number
  max_level: RiskName
  duration_s: number
}

export interface PlannedRoute {
  id: number
  name: string
  engine: 'valhalla-truck' | 'osrm-car' | string
  geometry: [number, number][] // [lon, lat]
  distance_mi: number
  duration_s: number
  arrival: string
  checkpoints: Checkpoint[]
  summary: RouteSummary
  positions: ([number, number] | null)[] // [lat, lon] per heatmap hour
  rank: number
  recommended: boolean
}

export interface HeatPoint {
  lat: number
  lon: number
  risk: number[]
  score: number[] // continuous 0-4, for heatmap weight
}

export interface Plan {
  origin: { lat: number; lon: number; label: string }
  destination: { lat: number; lon: number; label: string }
  departure: string
  load_lb: number
  interval_mi: number
  routes: PlannedRoute[]
  recommendation: { route_id: number; reason: string }
  weather_grid_deg: number
  heatmap: { step_deg: number; start: string; hours: string[]; points: HeatPoint[] }
}

export interface TripRequest {
  origin: string
  destination: string
  departure: string // ISO with offset
  load_lb: number
  interval_mi: 10 | 25 | 50
}

export interface Place { lat: number; lon: number; label: string }

const LATLON = /^\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*$/
const places = new Map<string, Place>()

async function getJson(url: string, signal: AbortSignal): Promise<unknown> {
  const res = await fetch(url, { signal })
  if (!res.ok) throw new Error(String(res.status))
  return res.json()
}

async function nominatim(q: string, signal: AbortSignal): Promise<Place | null> {
  const hits = await getJson(`https://nominatim.openstreetmap.org/search?format=json&limit=1&q=${encodeURIComponent(q)}`, signal) as
    { lat: string; lon: string; display_name: string }[]
  return hits[0] ? { lat: Number(hits[0].lat), lon: Number(hits[0].lon), label: hits[0].display_name } : null
}

type PhotonFeature = { geometry: { coordinates: [number, number] }; properties: Record<string, string | undefined> }

function fromPhoton(hit: PhotonFeature): Place {
  const { name, state, country } = hit.properties
  const label = [...new Set([name, state, country].filter(Boolean))].join(', ')
  return { lat: hit.geometry.coordinates[1], lon: hit.geometry.coordinates[0], label }
}

async function photon(q: string, signal: AbortSignal): Promise<Place | null> {
  const data = await getJson(`https://photon.komoot.io/api/?limit=1&q=${encodeURIComponent(q)}`, signal) as
    { features: PhotonFeature[] }
  return data.features[0] ? fromPhoton(data.features[0]) : null
}

/** Cities and towns matching partly typed text, biased towards the middle of the US. */
export async function suggestPlaces(q: string, signal: AbortSignal): Promise<Place[]> {
  const data = await getJson('https://photon.komoot.io/api/?limit=6&lang=en&lat=39.8&lon=-98.6' +
    `&osm_tag=place:city&osm_tag=place:town&q=${encodeURIComponent(q)}`, signal) as { features: PhotonFeature[] }
  // US results first: the risk rules and units are for US trucking.
  const features = [...data.features].sort((a, b) =>
    Number(b.properties.countrycode === 'US') - Number(a.properties.countrycode === 'US'))
  const found = [...new Map(features.map(fromPhoton).map(p => [p.label, p])).values()]
  // Picking a suggestion then needs no second lookup.
  for (const place of found) places.set(place.label.toLowerCase(), place)
  return found
}

/** Place name or "lat, lon" to coordinates, looked up from the visitor's browser. */
export async function geocode(query: string, signal: AbortSignal): Promise<Place> {
  const m = LATLON.exec(query)
  if (m) return { lat: Number(m[1]), lon: Number(m[2]), label: `${Number(m[1]).toFixed(4)}, ${Number(m[2]).toFixed(4)}` }
  const key = query.trim().toLowerCase()
  const cached = places.get(key)
  if (cached) return cached
  let place: Place | null
  try {
    place = await nominatim(query, signal)
  } catch (err) {
    if (signal.aborted) throw err
    try {
      place = await photon(query, signal)
    } catch (err2) {
      if (signal.aborted) throw err2
      throw new Error(`Place search is unavailable. Try "lat, lon" for ${query}.`)
    }
  }
  if (!place || !Number.isFinite(place.lat) || !Number.isFinite(place.lon)) {
    throw new Error(`Could not find "${query}". Try including the state.`)
  }
  places.set(key, place)
  return place
}

async function postPlan(body: object, signal: AbortSignal) {
  const res = await fetch('/api/plan', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
  const data = await res.json().catch(() => null)
  if (!res.ok) throw new Error(data?.error ?? `Request failed (${res.status})`)
  return data
}

/** Forecasts are fetched by the browser: Open-Meteo's free quota is per IP, and hosting IPs are shared. */
async function fetchForecasts(urls: string[], signal: AbortSignal): Promise<unknown[]> {
  return Promise.all(urls.map(async url => {
    if (!url.startsWith('https://api.open-meteo.com/')) throw new Error('Unexpected forecast address.')
    const res = await fetch(url, { signal })
    if (res.status === 429) throw new Error('The weather service is busy. Try again in a minute.')
    if (!res.ok) throw new Error(`Weather service error (${res.status}).`)
    return res.json()
  }))
}

function checkPlan(body: Plan | null): Plan {
  if (!body?.routes?.length || body.heatmap?.hours?.length !== 49) {
    throw new Error('Incomplete trip data. Please try again.')
  }
  return body
}

export async function planTrip(req: TripRequest | null, signal: AbortSignal): Promise<Plan> {
  if (!req) {
    const res = await fetch('/api/example', { signal })
    const body = await res.json().catch(() => null)
    if (!res.ok) throw new Error(body?.error ?? `Request failed (${res.status})`)
    return checkPlan(body)
  }
  const origin = await geocode(req.origin, signal)
  const destination = await geocode(req.destination, signal)
  const trip = { ...req, origin, destination }
  const first = await postPlan(trip, signal)
  if (!first.weather_urls) return checkPlan(first)
  const forecasts = await fetchForecasts(first.weather_urls, signal)
  return checkPlan(await postPlan({ ...trip, forecasts, weather_token: first.weather_token }, signal))
}
