import type { RiskName } from './api'

export const RISK_LEVELS: RiskName[] = ['Low', 'Moderate', 'High', 'Severe', 'No Travel']

export const RISK_COLORS: Record<RiskName, string> = {
  Low: '#3FA36B',
  Moderate: '#E2B93B',
  High: '#E8782E',
  Severe: '#C9342D',
  'No Travel': '#5B2A86',
}

// Distinct line colours for the three routes; risk colours stay reserved for risk.
// Route lines avoid every risk hue, so a line is never read as a risk level.
export const ROUTE_COLORS = ['#006457', '#2866ca', '#5b6472']

export function duration(seconds: number): string {
  const h = Math.floor(Math.round(seconds / 60) / 60)
  const m = Math.round(seconds / 60) % 60
  return h ? `${h} h ${m.toString().padStart(2, '0')} min` : `${m} min`
}

const dayTime = new Intl.DateTimeFormat(undefined, {
  weekday: 'short',
  hour: 'numeric',
  minute: '2-digit',
})

export function when(iso: string): string {
  return dayTime.format(new Date(iso))
}

export function miles(n: number): string {
  return `${Math.round(n).toLocaleString()} mi`
}

/** Value for a datetime-local input, in the browser's own time zone. */
export function toLocalInput(d: Date): string {
  const pad = (n: number) => n.toString().padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** datetime-local value to ISO 8601 with the browser's UTC offset. */
export function localInputToIso(value: string): string {
  return new Date(value).toISOString()
}
