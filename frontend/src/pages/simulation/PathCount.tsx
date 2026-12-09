import { useId, useState } from 'react'
import { MAX_SAMPLE_PATHS } from '../../services/api/simulation'

/** How many simulated paths to draw over the fan; 0 draws none. Applied on Enter or on leaving. */
export default function PathCount({ value, max, loading, onChange }: { value: number; max: number; loading: boolean; onChange: (count: number) => void }) {
  const id = useId()
  const limit = Math.min(max, MAX_SAMPLE_PATHS)
  const [text, setText] = useState(String(value))
  const apply = () => {
    const count = Math.min(limit, Math.max(0, Math.floor(Number(text) || 0)))
    setText(String(count))
    onChange(count)
  }
  return (
    <div className="mb-2 flex flex-wrap items-center gap-2 text-xs text-[var(--color-text-muted)]">
      <label htmlFor={id}>Paths to draw</label>
      <input
        id={id}
        data-testid="path-count"
        type="number"
        min={0}
        max={limit}
        className="w-24 rounded border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-xs text-[var(--color-text-primary)]"
        value={text}
        onChange={(event) => setText(event.target.value)}
        onBlur={apply}
        onKeyDown={(event) => event.key === 'Enter' && apply()}
      />
      <span>0 to {limit}</span>
      {loading && <span role="status">Loading paths…</span>}
    </div>
  )
}
