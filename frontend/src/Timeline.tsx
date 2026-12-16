import { useEffect, useState } from 'react'
import type { CSSProperties } from 'react'
import { when } from './format'

interface TimelineProps {
  hour: number
  setHour: (value: number) => void
  hours: string[]
  heat: boolean
  setHeat: (enabled: boolean) => void
  arrived: boolean
}

export default function Timeline({hour, setHour, hours, heat, setHeat, arrived}: TimelineProps) {
  const [playing, setPlaying] = useState(false)
  useEffect(() => {
    if (!playing) return
    const timer = setTimeout(() => {
      if (hour === 48) setPlaying(false)
      else setHour(hour + 1)
    }, 650)
    return () => clearTimeout(timer)
  }, [hour, setHour, playing])

  return <div className="timeline">
    <div className="line">
      <b>Corridor forecast</b>
      <label><input type="checkbox" checked={heat} onChange={e => setHeat(e.target.checked)} />Heatmap</label>
    </div>
    <div className="player">
      <button aria-label={playing ? 'Pause forecast' : 'Play forecast'} onClick={() => {
        if (hour === 48) setHour(0)
        setPlaying(!playing)
      }}>{playing ? 'Ⅱ' : '▶'}</button>
      <div className="track">
        <input type="range" min="0" max="48" value={hour} style={{ '--p': hour / 48 } as CSSProperties}
          aria-label="Hours after departure" aria-valuetext={`+${hour} hours, ${when(hours[hour])}`}
          onChange={e => { setPlaying(false); setHour(Number(e.target.value)) }} />
        <div className="line">{[0, 12, 24, 36, 48].map(h => <span key={h}>+{h}h</span>)}</div>
      </div>
      <output><b>{when(hours[hour])}</b><small>+{hour}h · {arrived ? 'Arrived' : hour ? 'In transit' : 'Departure'}</small></output>
    </div>
  </div>
}
