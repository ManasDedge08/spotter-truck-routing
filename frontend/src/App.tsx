import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { planTrip, type Plan, type TripRequest } from './api'
import { localInputToIso, toLocalInput, RISK_LEVELS, RISK_COLORS, when } from './format'
import RouteList from './RouteList'
import TripMap from './TripMap'
import Timeline from './Timeline'
import PlaceInput from './PlaceInput'

const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
const ahead = (hours: number) => toLocalInput(new Date(Date.now() + hours * 3600000))

function TripForm({ busy, submit, cancel }: {
  busy: boolean
  submit: (trip: TripRequest) => void
  cancel: () => void
}) {
  const [origin, setOrigin] = useState('Chicago, IL')
  const [destination, setDestination] = useState('Denver, CO')
  const [departure, setDeparture] = useState(() => ahead(1))
  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    submit({
      origin: origin.trim(), destination: destination.trim(),
      departure: localInputToIso(departure),
      load_lb: Number(data.get('load')),
      interval_mi: Number(data.get('interval')) as TripRequest['interval_mi'],
    })
  }
  return <form onSubmit={handleSubmit}>
    <fieldset disabled={busy}>
      <div className="places">
        <PlaceInput label="Origin" value={origin} onChange={setOrigin} />
        <button type="button" className="swap" aria-label="Swap origin and destination" onClick={() => {
          setOrigin(destination)
          setDestination(origin)
        }}>⇄</button>
        <PlaceInput label="Destination" value={destination} onChange={setDestination} />
      </div>
      <label>Departure<span className="sep" aria-hidden="true">·</span>local time<input type="datetime-local" value={departure} onChange={e => setDeparture(e.target.value)}
        min={ahead(0)} max={ahead(168)} required /></label>
      <label>Load (lb)<input name="load" type="number" min="0" max="120000" defaultValue="42000" required /></label>
      <label>Checkpoints<select name="interval" defaultValue="25">
        {[10, 25, 50].map(n => <option key={n} value={n}>Every {n} mi</option>)}
      </select></label>
    </fieldset>
    {busy ? <button type="button" className="submit" onClick={cancel}>Cancel</button>
      : <button className="submit">Plan trip <span aria-hidden="true">↗</span></button>}
  </form>
}

export default function App() {
  const [plan, setPlan] = useState<Plan | null>(null)
  const [selected, setSelected] = useState(0)
  const [hour, setHour] = useState(0)
  const [heat, setHeat] = useState(true)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const request = useRef<AbortController | null>(null)

  async function load(trip: TripRequest) {
    request.current?.abort()
    const controller = new AbortController()
    request.current = controller
    setBusy(true)
    setError('')
    const timeout = setTimeout(() => controller.abort('timeout'), 85000)
    try {
      const result = await planTrip(trip, controller.signal)
      if (controller.signal.aborted) return
      setPlan(result)
      setSelected(result.recommendation.route_id)
      setHour(0)
    } catch (err) {
      if (controller.signal.reason === 'timeout') setError('Planning timed out. Please retry in a minute.')
      else if (!controller.signal.aborted) setError(err instanceof Error ? err.message : 'Unable to load routes.')
    } finally {
      clearTimeout(timeout)
      if (request.current === controller) setBusy(false)
    }
  }

  useEffect(() => {
    const controller = new AbortController()
    request.current = controller
    planTrip(null, controller.signal).then(result => {
      if (controller.signal.aborted) return
      setPlan(result)
      setSelected(result.recommendation.route_id)
    }).catch(() => {
      if (!controller.signal.aborted) setError('Example unavailable. Try planning a live trip.')
    })
    return () => request.current?.abort()
  }, [])

  const example = plan?.routes[0].engine === 'example'
  const route = plan?.routes.find(r => r.id === selected)
  return <>
    <header>
      <h1><img src="/favicon.svg" width="36" height="36" alt="" />Roadwise</h1>
      <span>Truck route planner</span>
      <small>Times in {zone.replaceAll('_', ' ')}</small>
    </header>
    <TripForm busy={busy} submit={load} cancel={() => request.current?.abort()} />
    {error && <div className="alert" role="alert">{error} {plan && 'Showing the previous trip.'}</div>}
    {busy && <div className="loading" role="status">Finding routes and checking the forecast at each arrival time…</div>}
    <main>
      <aside aria-label="Trip results">
        {plan ? <>
          <div className="overview">
            <strong>{example ? 'Example trip · simulated' : 'Planned trip'}</strong>
            <h2 title={plan.origin.label + ' to ' + plan.destination.label}>
              {plan.origin.label.split(',')[0]} → {plan.destination.label.split(',')[0]}
            </h2>
            <p>{when(plan.departure)}<span className="sep" aria-hidden="true">·</span>{plan.load_lb.toLocaleString()} lb<span className="sep" aria-hidden="true">·</span>Every {plan.interval_mi} mi</p>
          </div>
          <RouteList key={plan.departure + plan.origin.label + plan.destination.label} plan={plan} selected={selected} onSelect={setSelected} />
        </> : <p role="status">{error ? 'Enter a trip above to compare routes.' : 'Loading example trip…'}</p>}
      </aside>
      <section className="workspace" aria-label="Route map and forecast">
        <div className="map-frame">
          <TripMap plan={plan} selected={selected} onSelect={setSelected} hour={hour} heat={heat} />
          <div className="legend">{RISK_LEVELS.map(name =>
            <span key={name}><i style={{background: RISK_COLORS[name]}} />{name}</span>)}</div>
        </div>
        {plan && route && <Timeline key={plan.departure} hour={hour} setHour={setHour}
          hours={plan.heatmap.hours} heat={heat} setHeat={setHeat} arrived={!route.positions[hour]} />}
      </section>
    </main>
  </>
}
