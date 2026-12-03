import clsx from 'clsx'
import { useId } from 'react'
import { HORIZONS, type RunSizeCheck, type RunSizeInput } from './runSize'

const FIELD =
  'w-full rounded border border-[var(--color-border-control)] bg-[var(--color-bg-1)] px-3 py-1.5 text-sm mono text-[var(--color-text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-accent)] aria-[invalid=true]:border-[var(--color-risk-severe)] disabled:opacity-60'

/** Paths, time steps and an optional seed, with what is wrong named in text beside each field. */
export default function RunSizeFields({
  value,
  check,
  instruments,
  disabled,
  onChange,
}: {
  value: RunSizeInput
  check: RunSizeCheck
  instruments: number
  disabled?: boolean
  onChange: (value: RunSizeInput) => void
}) {
  return (
    <div className="flex flex-col gap-3">
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Field
          label="Paths"
          testId="run-paths"
          value={value.paths}
          error={check.errors.paths}
          disabled={disabled}
          onChange={(paths) => onChange({ ...value, paths })}
        />
        <Field
          label="Time Steps (trading days)"
          testId="run-steps"
          value={value.steps}
          error={check.errors.steps}
          disabled={disabled}
          onChange={(steps) => onChange({ ...value, steps })}
        />
      </div>
      <div className="flex flex-wrap gap-2" role="group" aria-label="Horizon">
        {HORIZONS.map((h) => {
          const chosen = value.steps.trim() === String(h.steps)
          return (
            <button
              key={h.steps}
              type="button"
              disabled={disabled}
              aria-pressed={chosen}
              onClick={() => onChange({ ...value, steps: String(h.steps) })}
              className={clsx(
                'rounded border px-2.5 py-1 text-xs disabled:opacity-60',
                chosen
                  ? 'border-[var(--color-accent-strong)] bg-[var(--color-accent)]/8 font-semibold text-[var(--color-accent-strong)]'
                  : 'border-[var(--color-border-strong)] text-[var(--color-text-secondary)]',
              )}
            >
              {h.label}
            </button>
          )
        })}
      </div>
      <Field
        label="Seed (optional)"
        testId="run-seed"
        value={value.seed}
        placeholder="drawn by the server"
        hint="The same seed and settings give the same run."
        error={check.errors.seed}
        disabled={disabled}
        onChange={(seed) => onChange({ ...value, seed })}
      />
      {check.errors.total ? (
        <p role="alert" data-testid="run-too-large" className="text-xs text-[var(--color-risk-severe)]">
          {check.errors.total}
        </p>
      ) : (
        check.total !== null &&
        instruments > 0 && (
          <p role="status" data-testid="run-size" className="text-xs text-[var(--color-text-muted)]">
            {check.total.toLocaleString()} prices across {instruments} instrument{instruments === 1 ? '' : 's'}.
            {check.storedInFull === false &&
              ' Too large to store every path: quantiles are stored and paths are rebuilt from the seed.'}
          </p>
        )
      )}
    </div>
  )
}

function Field({
  label,
  testId,
  value,
  placeholder,
  hint,
  error,
  disabled,
  onChange,
}: {
  label: string
  testId: string
  value: string
  placeholder?: string
  hint?: string
  error?: string
  disabled?: boolean
  onChange: (value: string) => void
}) {
  const id = useId()
  const noteId = useId()
  const note = error ?? hint
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-xs text-[var(--color-text-muted)]">
        {label}
      </label>
      <input
        id={id}
        data-testid={testId}
        type="text"
        inputMode="numeric"
        autoComplete="off"
        className={FIELD}
        value={value}
        placeholder={placeholder}
        disabled={disabled}
        aria-invalid={Boolean(error)}
        aria-describedby={note ? noteId : undefined}
        onChange={(event) => onChange(event.target.value)}
      />
      {note && (
        <p id={noteId} className={clsx('text-xs', error ? 'text-[var(--color-risk-severe)]' : 'text-[var(--color-text-muted)]')}>
          {note}
        </p>
      )}
    </div>
  )
}
