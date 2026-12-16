import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { LngLatBounds, Map, Marker, MercatorCoordinate, NavigationControl, setWorkerUrl } from 'maplibre-gl'
import type { GeoJSONSource, ImageSource, StyleSpecification } from 'maplibre-gl'
import type { FeatureCollection } from 'geojson'
import type { Plan, PlannedRoute } from './api'
import { duration, miles, RISK_COLORS, RISK_LEVELS, routeColor, when } from './format'
import 'maplibre-gl/dist/maplibre-gl.css'
import './TripMap.css'
import workerUrl from 'maplibre-gl/dist/maplibre-gl-worker.mjs?url'

// Vite needs a static import to emit MapLibre's separate worker in production.
setWorkerUrl(workerUrl)

interface Props {
  plan: Plan | null
  selected: number
  onSelect: (id: number) => void
  hour: number
  heat: boolean
  dark: boolean
}

/** A theme colour from index.css. MapLibre paints with real colours, not CSS variables. */
const css = (name: string) => getComputedStyle(document.documentElement).getPropertyValue(name).trim()

const empty: FeatureCollection = { type: 'FeatureCollection', features: [] }
/** Our layers on top of the basemap, coloured for the current theme. */
function overlay(): StyleSpecification {
  return {
    version: 8,
    sources: {
      weather: { type: 'image', coordinates: [[-1, 1], [1, 1], [1, -1], [-1, -1]] },
      trip: { type: 'geojson', data: empty },
    },
    layers: [
      { id: 'weather', type: 'raster', source: 'weather', paint: { 'raster-opacity': Number(css('--heat-opacity')), 'raster-fade-duration': 0 } },
      {
        id: 'outline', type: 'line', source: 'trip', filter: ['==', '$type', 'LineString'],
        paint: { 'line-width': 9, 'line-color': css('--casing') },
      },
      {
        id: 'routes', type: 'line', source: 'trip', filter: ['==', '$type', 'LineString'],
        layout: { 'line-cap': 'round', 'line-join': 'round', 'line-sort-key': ['get', 'order'] },
        // Colour by route id in the style, not the data, so a theme switch recolours lines in the same frame.
        paint: { 'line-width': ['case', ['==', ['get', 'order'], 1], 6, 4], 'line-color': ['match', ['get', 'id'], 0, css('--route-0'), 1, css('--route-1'), css('--route-2')] },
      },
      {
        id: 'stops', type: 'circle', source: 'trip', filter: ['==', '$type', 'Point'],
        layout: { 'circle-sort-key': ['get', 'order'] },
        paint: {
          'circle-radius': ['interpolate', ['linear'], ['zoom'], 3, ['+', 1, ['get', 'order']], 8, ['+', 3, ['*', 2, ['get', 'order']]], 12, 7],
          'circle-color': ['get', 'color'], 'circle-stroke-color': css('--casing'),
          'circle-stroke-width': ['case', ['==', ['get', 'order'], 1], 1.5, 0.8],
        },
      },
    ],
  }
}

/** Tint the dark basemap's land and water to the page palette, so map and panels read as one surface. */
function tint(layers: StyleSpecification['layers']): StyleSpecification['layers'] {
  const land = css('--map-land'), water = css('--map-water')
  if (!land) return layers
  const fill = css('--map-fill') || land, road = css('--map-road'), border = css('--map-boundary')
  const label = css('--map-label'), halo = css('--map-halo')
  return layers.map(layer => {
    if (layer.type === 'background') return { ...layer, paint: { ...layer.paint, 'background-color': land } }
    if (layer.type === 'fill') return { ...layer, paint: { ...layer.paint, 'fill-color': layer.id === 'water' ? water : fill } }
    if (layer.type === 'line' && road && /highway|road|railway|aeroway/.test(layer.id)) return { ...layer, paint: { ...layer.paint, 'line-color': road } }
    if (layer.type === 'line' && border && layer.id.startsWith('boundary')) return { ...layer, paint: { ...layer.paint, 'line-color': border } }
    if (layer.type === 'symbol' && label) return { ...layer, paint: { ...layer.paint, 'text-color': label, 'text-halo-color': halo } }
    return layer
  })
}

function features(plan: Plan, selected: number): FeatureCollection {
  const data: FeatureCollection = { type: 'FeatureCollection', features: [] }
  for (const { id, geometry, checkpoints } of plan.routes) {
    const order = Number(id === selected)
    data.features.push({
      type: 'Feature', geometry: { type: 'LineString', coordinates: geometry },
      properties: { id, order },
    })
    checkpoints.forEach(({ lon, lat, risk }, index) => data.features.push({
      type: 'Feature', geometry: { type: 'Point', coordinates: [lon, lat] },
      properties: { id, index, order, color: RISK_COLORS[risk] },
    }))
  }
  return data
}

// Paint weather values, not point density. A cluster of calm cells must stay green.
function paintWeather(map: Map, { points, step_deg }: Plan['heatmap'], hour: number) {
  if (!points.length) return
  const radius = 18
  const calm = Number(css('--heat-calm')), lowCap = Number(css('--heat-low') || 1)
  const scale = 360 * radius / (1.4 * step_deg)
  const cells = points.map(p => ({
    ...MercatorCoordinate.fromLngLat([p.lon, p.lat]), level: p.risk[hour], score: p.score[hour],
  })).sort((a, b) => a.score - b.score)
  const xs = cells.map(p => p.x), ys = cells.map(p => p.y)
  const left = Math.min(...xs) - radius / scale, top = Math.min(...ys) - radius / scale
  const right = Math.max(...xs) + radius / scale, bottom = Math.max(...ys) + radius / scale
  const image = document.createElement('canvas')
  image.width = Math.ceil((right - left) * scale)
  image.height = Math.ceil((bottom - top) * scale)
  const ctx = image.getContext('2d')!
  for (const cell of cells) {
    const x = (cell.x - left) * scale, y = (cell.y - top) * scale
    const color = RISK_COLORS[RISK_LEVELS[cell.level]]
    const glow = ctx.createRadialGradient(x, y, 0, x, y, radius)
    glow.addColorStop(0, color)
    glow.addColorStop(0.42, color + 'cc')
    glow.addColorStop(1, color + '00')
    // Low-risk cells can be capped so calm weather stays a faint wash and storms carry the colour.
    ctx.globalAlpha = Math.min(cell.level ? 1 : lowCap, calm + cell.score * 0.25)
    ctx.fillStyle = glow
    ctx.fillRect(x - radius, y - radius, 2 * radius, 2 * radius)
  }
  const corner = (x: number, y: number) => new MercatorCoordinate(x, y).toLngLat().toArray()
  map.getSource<ImageSource>('weather')!.updateImage({
    image, coordinates: [corner(left, top), corner(right, top), corner(right, bottom), corner(left, bottom)],
  })
}

// Both basemaps are fetched once and kept, so a theme switch restyles the map in the same frame as the page.
const basemaps: Record<string, Promise<StyleSpecification>> = {}
function basemap(name: 'dark' | 'positron', signal: AbortSignal): Promise<StyleSpecification> {
  basemaps[name] ??= fetch(`https://tiles.openfreemap.org/styles/${name}`, { signal: AbortSignal.timeout(5000) })
    .then(res => { if (!res.ok) throw new Error('Basemap unavailable'); return res.json() })
  basemaps[name].catch(() => delete basemaps[name])  // a failure is retried next time
  return Promise.race([basemaps[name], new Promise<never>((_, reject) => signal.addEventListener('abort', reject))])
}

const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches

/** Frame every route. `ms` > 0 glides the camera so the move from the last trip stays legible. */
function fit(map: Map, plan: Plan, ms = 0) {
  const bounds = new LngLatBounds()
  for (const route of plan.routes) for (const p of route.geometry) bounds.extend(p)
  const side = Math.min(80, map.getContainer().clientWidth * 0.18)
  map.fitBounds(bounds, {
    padding: { top: 92, right: side, bottom: 82, left: side }, maxZoom: 13,
    duration: reducedMotion() ? 0 : ms, easing: t => 1 - Math.pow(1 - t, 3),
  })
}

function pin(className: string, label: string) {
  const element = document.createElement('span')
  element.className = className
  element.setAttribute('aria-label', label)
  element.title = label
  return element
}

export default function TripMap({ plan, selected, onSelect, hour, heat, dark }: Props) {
  const container = useRef<HTMLDivElement>(null)
  const instance = useRef<Map>(null)
  const [map, setMap] = useState<Map>()
  const [styled, setStyled] = useState(0)  // bumps each time a basemap finishes loading
  const fitted = useRef(false)
  const [failed, setFailed] = useState(false)
  const [offline, setOffline] = useState(false)
  const [focus, setFocus] = useState<{ route: PlannedRoute, index: number }>()
  const route = plan?.routes.find(r => r.id === selected)
  const index = focus && focus.route === route ? focus.index : -1
  const stop = route?.checkpoints[index]
  const position = route?.positions[hour]

  // Layout effects (create, then restyle) so a theme switch reaches the map in the same frame as the page.
  useLayoutEffect(() => {
    let created: Map
    try {
      created = new Map({
        container: container.current!, center: [-98, 39], zoom: 3.5,
        renderWorldCopies: false, dragRotate: false, maxPitch: 0,
      })
    } catch {
      const frame = requestAnimationFrame(() => setFailed(true))
      return () => cancelAnimationFrame(frame)
    }
    created.addControl(new NavigationControl({ showCompass: false }))
    created.once('style.load', () => setMap(created))
    created.on('style.load', () => setStyled(n => n + 1))
    instance.current = created
    return () => { instance.current = null; created.remove() }
  }, [])

  // Load the basemap for the theme. A new style drops our sources, so the effects below
  // depend on `styled` and repaint routes and weather once it has loaded.
  useLayoutEffect(() => {
    const map = instance.current
    if (!map) return
    const controller = new AbortController()
    // Keep route and forecast layers usable if the basemap service is down.
    async function loadStyle(map: Map) {
      try {
        const base = await basemap(dark ? 'dark' : 'positron', controller.signal)
        if (controller.signal.aborted) return
        void basemap(dark ? 'positron' : 'dark', controller.signal).catch(() => {})  // warm the other theme
        const ours = overlay()
        setOffline(false)
        map.setStyle({
          ...base, sources: { ...base.sources, ...ours.sources }, layers: [...tint(base.layers), ...ours.layers],
          transition: { duration: 0, delay: 0 },  // MapLibre fades paint over 300 ms by default; the page snaps, so the map does too
        }, {
          // Restyle in place on a theme change: loaded tiles and our route and weather data stay, so the
          // map changes colour in one frame instead of blanking while the new basemap loads.
          transformStyle: (previous, next) => previous?.sources.trip
            ? { ...next, sources: { ...next.sources, trip: previous.sources.trip, weather: previous.sources.weather } }
            : next,
        })
      } catch {
        if (controller.signal.aborted) return
        setOffline(true)
        map.setStyle(overlay(), { diff: false })
      }
    }
    void loadStyle(map)
    return () => controller.abort()
  }, [dark])

  useEffect(() => {
    if (!map || !styled) return
    void map.getSource<GeoJSONSource>('trip')!.setData(plan ? features(plan, selected) : empty)
  }, [map, styled, plan, selected])

  useEffect(() => {
    if (!map || !plan) return
    fit(map, plan, fitted.current ? 600 : 0)  // first trip appears in place; later trips glide
    fitted.current = true
    const markers = [plan.origin, plan.destination].map((place, i) => {
      const element = pin('trip-label', place.label)
      element.textContent = (i ? 'To ' : 'From ') + place.label.split(',')[0]
      return new Marker({ element, anchor: 'bottom', offset: [0, -17] })
        .setLngLat([place.lon, place.lat]).addTo(map)
    })
    return () => markers.forEach(m => m.remove())
  }, [map, plan])

  useEffect(() => {
    if (!map || !styled) return
    const visible = heat && !!plan?.heatmap.points.length
    const visibility = visible ? 'visible' : 'none'
    if (map.getLayoutProperty('weather', 'visibility') !== visibility) {
      map.setLayoutProperty('weather', 'visibility', visibility)
    }
    if (visible) paintWeather(map, plan.heatmap, hour)
  }, [map, styled, plan, hour, heat, dark])

  useEffect(() => {
    if (!map || !position) return
    const element = pin('trip-truck', 'Estimated truck position')
    const truck = new Marker({ element }).setLngLat([position[1], position[0]]).addTo(map)
    return () => { truck.remove() }
  }, [map, position])

  useEffect(() => {
    if (!map || !styled || !plan) return
    const click = map.on('click', ({ point: { x, y } }) => {
      const hits = map.queryRenderedFeatures([[x - 6, y - 6], [x + 6, y + 6]], { layers: ['stops', 'routes'] })
      const hit = hits[0]?.properties
      const picked = plan.routes.find(r => r.id === hit?.id)
      if (picked) onSelect(picked.id)
      setFocus(picked && hit.index != null ? { route: picked, index: hit.index } : undefined)
    })
    const enter = map.on('mouseenter', ['stops', 'routes'], () => { map.getCanvas().style.cursor = 'pointer' })
    const leave = map.on('mouseleave', ['stops', 'routes'], () => { map.getCanvas().style.cursor = '' })
    return () => { click.unsubscribe(); enter.unsubscribe(); leave.unsubscribe() }
  }, [map, styled, plan, onSelect])

  useEffect(() => {
    if (!map || !stop) return
    const marker = new Marker({ element: pin('trip-ring', 'Selected checkpoint') })
      .setLngLat([stop.lon, stop.lat]).addTo(map)
    const point = map.project([stop.lon, stop.lat])
    const { clientWidth, clientHeight } = map.getContainer()
    if (point.x < 18 || point.x > clientWidth - 18 || point.y < 48 || point.y > clientHeight - 158) {
      map.easeTo({ center: [stop.lon, stop.lat], offset: [0, -45], duration: reducedMotion() ? 0 : 220 })
    }
    return () => { marker.remove() }
  }, [map, stop])

  return <section className="trip-map" aria-label="Trip map" onKeyDown={e => {
    if (e.key === 'Escape') setFocus(undefined)
  }}>
    <div ref={container} className="trip-canvas" />
    {failed && <span className="trip-notice" role="status">Enable WebGL to use the map.</span>}
    {offline && <span className="trip-notice" role="status">Street tiles unavailable</span>}
    {map && plan && <button type="button" className="trip-fit" aria-label="Fit all routes"
      title="Fit all routes" onClick={() => { setFocus(undefined); fit(map, plan, 400) }}>
      <svg width="18" height="18" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden>
        <path d="M2 8V2h6m4 0h6v6m0 4v6h-6m-4 0H2v-6" />
      </svg>
    </button>}
    {route && <div role="group" className="trip-stops" aria-label="Checkpoint details">
      {stop && <div className="trip-info" aria-live="polite">
        <strong><span style={{ background: RISK_COLORS[stop.risk] }} />{stop.risk}<span className="sep" aria-hidden="true">·</span>{miles(stop.mile)}</strong>
        <button type="button" aria-label="Close details" onClick={() => setFocus(undefined)}>×</button>
        <div>ETA {when(stop.eta)}<span className="sep" aria-hidden="true">·</span>Wind {stop.wind_mph} mph</div>
        <div>Rain {stop.rain_in_hr}<span className="sep" aria-hidden="true">·</span>Snow {stop.snow_in_hr} in/hr</div>
        {stop.reasons.map(reason => <div key={reason}>{reason}</div>)}
      </div>}
      <div className="trip-switch">
        <button type="button" disabled={index <= 0} aria-label="Previous checkpoint"
          onClick={() => setFocus({ route, index: index - 1 })}>‹</button>
        <button type="button" title="Inspect checkpoints" aria-expanded={!!stop}
          onClick={() => setFocus(stop ? undefined : { route, index: 0 })}>
          <b style={{ color: routeColor(selected) }}>{route.name}</b>
          <span className="sep" aria-hidden="true">·</span>{stop ? `${index + 1} / ${route.checkpoints.length}` : duration(route.duration_s)}
        </button>
        <button type="button" disabled={index === route.checkpoints.length - 1} aria-label="Next checkpoint"
          onClick={() => setFocus({ route, index: index + 1 })}>›</button>
      </div>
    </div>}
  </section>
}
