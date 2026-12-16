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

export async function planTrip(req: TripRequest | null, signal: AbortSignal): Promise<Plan> {
  const res = await fetch(req ? '/api/plan' : '/api/example', req ? {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
    signal,
  } : { signal })
  const body = await res.json().catch(() => null)
  if (!res.ok) throw new Error(body?.error ?? `Request failed (${res.status})`)
  if (!body?.routes?.length || body.heatmap?.hours?.length !== 49) {
    throw new Error('Incomplete trip data. Please try again.')
  }
  return body as Plan
}
