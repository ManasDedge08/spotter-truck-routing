import assert from 'node:assert/strict'
import { test } from 'node:test'
import { duration, localInputToIso, toLocalInput } from './src/format.ts'
import { planTrip } from './src/api.ts'

test('minute rounding carries into hours', () => {
  assert.equal(duration(3599), '1 h 00 min')
  assert.equal(duration(7199), '2 h 00 min')
})

test('local departure survives the UTC round trip', () => {
  const departure = '2026-12-17T17:45'
  assert.equal(toLocalInput(new Date(localInputToIso(departure))), departure)
})

test('trip failures stay visible instead of substituting the example', async t => {
  const trip = {origin: 'Chicago', destination: 'Denver', load_lb: 42000, interval_mi: 25, departure: new Date().toISOString()}
  const signal = new AbortController().signal
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/plan')
    assert.deepEqual(JSON.parse(options.body), trip)
    assert.equal(options.signal, signal)
    return Response.json({ error: 'Forecast unavailable' }, { status: 502 })
  })
  await assert.rejects(planTrip(trip, signal), /Forecast unavailable/)
})
