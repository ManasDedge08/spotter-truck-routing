import { useEffect, useRef, useState } from 'react'
import type { MouseEvent } from 'react'
import { flushSync } from 'react-dom'
import type { FormEvent } from 'react'
import { planTrip, type Plan, type TripRequest } from './api'
import { localInputToIso, toLocalInput, RISK_LEVELS, RISK_COLORS, when } from './format'
import RouteList from './RouteList'
import TripMap from './TripMap'
import Timeline from './Timeline'
import PlaceInput from './PlaceInput'

const zone = Intl.DateTimeFormat().resolvedOptions().timeZone
const darkQuery = matchMedia('(prefers-color-scheme: dark)')

/** Light or dark, as set by the script in index.html. A saved choice wins; otherwise follow the system. */
function useTheme() {
  const [dark, setDark] = useState(() => document.documentElement.dataset.theme === 'dark')
  // The attribute changes before React re-renders, so the map reads the new colours when it reacts.
  const apply = (next: boolean) => {
    const root = document.documentElement
    // Every colour changes in the same frame: hover fades would otherwise lag behind the rest.
    root.classList.add('switching')
    root.dataset.theme = next ? 'dark' : 'light'
    setDark(next)
    requestAnimationFrame(() => requestAnimationFrame(() => root.classList.remove('switching')))
  }
  useEffect(() => {
    const follow = (e: MediaQueryListEvent) => { if (!savedTheme()) apply(e.matches) }
    darkQuery.addEventListener('change', follow)
    return () => darkQuery.removeEventListener('change', follow)
  }, [])
  // The new theme opens as a circle from the button, so the change starts where the click did.
  // Full-screen, so 400 ms rather than the usual sub-300: the strong ease-out covers most of it in the first 150.
  const toggle = (event: MouseEvent<HTMLButtonElement>) => {
    const next = !dark
    try { localStorage.setItem('theme', next ? 'dark' : 'light') } catch { /* private mode: still switch */ }
    if (!document.startViewTransition) return apply(next)
    const { left, top, width, height } = event.currentTarget.getBoundingClientRect()
    const x = left + width / 2, y = top + height / 2
    const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y))
    const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches
    // No waiting inside the update: the browser runs no frames then. The new view is live, so the
    // map repaints into it during the reveal.
    const transition = document.startViewTransition(() => flushSync(() => apply(next)))
    void transition.ready.then(() => document.documentElement.animate(
      reduce ? { opacity: [0, 1] }
        : { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
      { duration: reduce ? 200 : 400, easing: 'cubic-bezier(0.23, 1, 0.32, 1)', pseudoElement: '::view-transition-new(root)' },
    ))
  }
  return [dark, toggle] as const
}

function savedTheme() {
  try { return localStorage.getItem('theme') } catch { return null }
}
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
  const [dark, toggleTheme] = useTheme()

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
      <a className="skip" href="#results">Skip to results</a>
      <h1><img src="/favicon.svg" width="36" height="36" alt="" />Roadwise</h1>
      <span>Truck route planner</span>
      <small>Times in {zone.replaceAll('_', ' ')}</small>
      <button type="button" className="theme" aria-pressed={dark} aria-label="Dark mode"
        title={dark ? 'Switch to light mode' : 'Switch to dark mode'} onClick={toggleTheme}>
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"
          strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
          <g className="sun"><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></g>
          <g className="moon"><path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5Z" /></g>
        </svg>
      </button>
    </header>
    <TripForm busy={busy} submit={load} cancel={() => request.current?.abort()} />
    {error && <div className="alert" role="alert">{error} {plan && 'Showing the previous trip.'}</div>}
    {busy && <div className="loading" role="status">Finding routes and checking the forecast at each arrival time…</div>}
    <main id="results" tabIndex={-1}>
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
          <TripMap plan={plan} selected={selected} onSelect={setSelected} hour={hour} heat={heat} dark={dark} />
          <div className="legend">{RISK_LEVELS.map(name =>
            <span key={name}><i style={{background: RISK_COLORS[name]}} />{name}</span>)}</div>
        </div>
        {plan && route && <Timeline key={plan.departure} hour={hour} setHour={setHour}
          hours={plan.heatmap.hours} heat={heat} setHeat={setHeat} arrived={!route.positions[hour]} />}
      </section>
    </main>
  </>
}
