import type { Plan, PlannedRoute } from './api'
import { RISK_COLORS, RISK_LEVELS, ROUTE_COLORS, duration, miles, when } from './format'

function RiskStrip({ route }: { route: PlannedRoute }) {
  const stops = route.checkpoints
  return <span className="strip" aria-hidden="true">
    {stops.slice(1).map((to, i) => {
      const from = stops[i]
      const risk = RISK_LEVELS[Math.max(to.level, from.level)]
      return <i key={i} style={{flex: to.mile - from.mile, background: RISK_COLORS[risk]}} />
    })}
  </span>
}

export default function RouteList({plan, selected, onSelect}: {
  plan: Plan
  selected: number
  onSelect: (id: number) => void
}) {
  const routes = [...plan.routes].sort((a, b) => a.rank - b.rank)
  const best = routes[0]
  const blocked = best.summary.max_level === 'No Travel'
  return <>
    <div className={blocked ? 'decision blocked' : 'decision'}>
      <strong>{blocked ? 'Delay departure' : best.name + ' recommended'}</strong>
      <p>{plan.recommendation.reason}</p>
    </div>
    {best.engine === 'osrm-car' && <p className="alert">Car routing only. Truck weight and clearance restrictions are unverified.</p>}
    {routes.length < 3 && <p>Only {routes.length} distinct {routes.length === 1 ? 'route' : 'routes'} available.</p>}
    <div className="choices">
      {routes.map(route => {
        const s = route.summary
        const color = ROUTE_COLORS[route.id]
        return <button key={route.id} className="choice" aria-pressed={selected === route.id}
          onClick={() => onSelect(route.id)} style={selected === route.id ? {borderColor: color} : undefined}>
          <span className="line"><b><i style={{background: color}} />{route.name}</b>
            <strong>{duration(route.duration_s)}</strong></span>
          <span className="line"><span>{miles(route.distance_mi)}</span> <span>ETA {when(route.arrival)}</span></span>
          <RiskStrip route={route} />
          <span className="line metrics"><span>{s.max_level === 'Low' ? 'All low risk' :
            RISK_LEVELS.slice(1).reverse().filter(n => s.miles_by_level[n] > 0)
              .map(n => n + ' ' + s.miles_by_level[n] + ' mi').join(' · ')}</span>
            <span>Avg {s.avg_risk.toFixed(2)}/4</span></span>
        </button>
      })}
    </div>
    <details>
      <summary>How routes are ranked</summary>
      <p>We minimize No Travel miles first, then Severe miles, High miles, distance-weighted risk and drive time. Each stretch takes the higher risk at its two ends.</p>
      <p>Strips show risk in travel order at checkpoint ETAs. The slider changes the weather layer and truck position only.</p>
      <p>Forecasts from Open-Meteo. For planning only. Verify road restrictions and current conditions before departure.</p>
    </details>
  </>
}
