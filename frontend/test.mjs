import assert from 'node:assert/strict'
import { test } from 'node:test'
import { duration, localInputToIso, toLocalInput } from './src/format.ts'
import { geocode, planTrip, suggestPlaces } from './src/api.ts'

test('minute rounding carries into hours', () => {
  assert.equal(duration(3599), '1 h 00 min')
  assert.equal(duration(7199), '2 h 00 min')
})

test('local departure survives the UTC round trip', () => {
  const departure = '2026-12-17T17:45'
  assert.equal(toLocalInput(new Date(localInputToIso(departure))), departure)
})

const trip = {origin: '41.88, -87.63', destination: '39.74, -104.99', load_lb: 42000, interval_mi: 25, departure: new Date().toISOString()}
const placed = {...trip, origin: {lat: 41.88, lon: -87.63, label: '41.8800, -87.6300'},
  destination: {lat: 39.74, lon: -104.99, label: '39.7400, -104.9900'}}

test('trip failures stay visible instead of substituting the example', async t => {
  const signal = new AbortController().signal
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/plan')
    assert.deepEqual(JSON.parse(options.body), placed)
    assert.equal(options.signal, signal)
    return Response.json({ error: 'Routing unavailable' }, { status: 502 })
  })
  await assert.rejects(planTrip(trip, signal), /Routing unavailable/)
})

test('browser fetches the forecasts the server asks for, then sends them back', async t => {
  const weatherUrl = 'https://api.open-meteo.com/v1/forecast?latitude=41.9'
  const plan = {routes: [{}], heatmap: {hours: Array(49).fill('')}}
  const posts = []
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    if (url === weatherUrl) return Response.json({hourly: {}})
    posts.push(JSON.parse(options.body))
    return Response.json(posts.length === 1 ? {weather_urls: [weatherUrl], weather_token: 't1'} : plan)
  })
  assert.deepEqual(await planTrip(trip, new AbortController().signal), plan)
  assert.deepEqual(posts[1], {...placed, forecasts: [{hourly: {}}], weather_token: 't1'})
})

test('server cannot point the browser at other hosts', async t => {
  t.mock.method(globalThis, 'fetch', async () => Response.json({weather_urls: ['https://evil.example/x']}))
  await assert.rejects(planTrip(trip, new AbortController().signal), /Unexpected forecast address/)
})

test('a picked suggestion is reused without a second place lookup', async t => {
  const feature = {geometry: {coordinates: [-104.99, 39.74]}, properties: {name: 'Denver', state: 'Colorado', country: 'United States'}}
  const fetch = t.mock.method(globalThis, 'fetch', async () => Response.json({features: [feature, feature]}))
  const signal = new AbortController().signal
  const found = await suggestPlaces('denv', signal)
  assert.deepEqual(found.map(p => p.label), ['Denver, Colorado, United States'])
  assert.deepEqual(await geocode('Denver, Colorado, United States', signal), found[0])
  assert.equal(fetch.mock.callCount(), 1)
})

test('city search falls back to Photon when Nominatim refuses', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', async url => url.startsWith('https://nominatim.')
    ? new Response('', {status: 403})
    : Response.json({features: [{geometry: {coordinates: [-97.74, 30.27]},
        properties: {name: 'Austin', state: 'Texas', country: 'United States'}}]}))
  const place = await geocode('Austin TX fallback test', new AbortController().signal)
  assert.deepEqual(place, {lat: 30.27, lon: -97.74, label: 'Austin, Texas, United States'})
  assert.equal(fetch.mock.callCount(), 2)
})

test('both place services down asks for coordinates', async t => {
  t.mock.method(globalThis, 'fetch', async () => new Response('', {status: 503}))
  await assert.rejects(geocode('Nowhere fallback test', new AbortController().signal), /Try "lat, lon"/)
})
