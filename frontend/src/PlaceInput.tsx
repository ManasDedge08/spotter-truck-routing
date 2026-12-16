import { useEffect, useId, useState, type KeyboardEvent } from 'react'
import { suggestPlaces, type Place } from './api'

/** Text box that suggests matching cities while you type. Typing "lat, lon" still works. */
export default function PlaceInput({ label, value, onChange }: {
  label: string
  value: string
  onChange: (value: string) => void
}) {
  const listId = useId()
  const [options, setOptions] = useState<Place[]>([])
  const [open, setOpen] = useState(false)
  const [active, setActive] = useState(-1)

  useEffect(() => {
    if (!open || value.trim().length < 3 || /^[\s\d.,-]+$/.test(value)) return
    const controller = new AbortController()
    const timer = setTimeout(() => {
      suggestPlaces(value, controller.signal)
        .then(found => { setOptions(found); setActive(-1) })
        .catch(() => { if (!controller.signal.aborted) setOptions([]) })
    }, 250)
    return () => { clearTimeout(timer); controller.abort() }
  }, [value, open])

  const visible = open && value.trim().length >= 3 && options.length > 0
  function choose(place: Place) {
    onChange(place.label)
    setOpen(false)
  }
  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (!visible) return
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive(i => (i + step + options.length) % options.length)
    } else if (event.key === 'Enter' && active >= 0) {
      event.preventDefault()
      choose(options[active])
    } else if (event.key === 'Escape') {
      setOpen(false)
    }
  }

  return <label className="place">{label}
    <input value={value} required maxLength={160} placeholder="City or lat, lon" autoComplete="off"
      role="combobox" aria-autocomplete="list" aria-expanded={visible} aria-controls={listId}
      aria-activedescendant={visible && active >= 0 ? `${listId}-${active}` : undefined}
      onChange={e => { onChange(e.target.value); setOpen(true) }}
      onBlur={() => setOpen(false)} onKeyDown={onKeyDown} />
    {visible && <ul id={listId} role="listbox" className="suggestions">
      {options.map((place, i) => <li key={place.label + i} id={`${listId}-${i}`} role="option"
        aria-selected={i === active} onMouseDown={e => { e.preventDefault(); choose(place) }}>
        {place.label}
      </li>)}
    </ul>}
  </label>
}
