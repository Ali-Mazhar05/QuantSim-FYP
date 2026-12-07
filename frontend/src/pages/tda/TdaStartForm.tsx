import clsx from 'clsx'
import { Play } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import Button from '../../components/forms/Button'
import DateRange from '../../components/forms/DateRange'
import { isInverted } from '../../components/forms/dateWindow'
import Panel from '../../components/layout/Panel'
import { classifyError } from '../../hooks/apiError'
import { useInstruments } from '../../hooks/useInstruments'
import { useStartAnalysis } from '../../hooks/useTda'
import { ErrorNotice, Forbidden, Loading } from './tdaStates'

/** The basket size the service accepts (ADR 07 D1). */
export const MIN_NAMES = 8
export const MAX_NAMES = 40

const FIELD =
  'w-24 rounded border border-[var(--color-border-control)] bg-[var(--color-bg-1)] px-3 py-1.5 text-sm text-[var(--color-text-primary)] focus-visible:outline focus-visible:outline-2 focus-visible:outline-[var(--color-accent)]'
const LABEL = 'text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]'

const isoDay = (date: Date) => date.toISOString().slice(0, 10)

/** The last 18 months, as the live check uses. */
function defaultRange() {
  const end = new Date()
  const start = new Date(end.getTime() - 548 * 24 * 3600 * 1000)
  return { from: isoDay(start), to: isoDay(end) }
}

/** The start form (ADR 06 amendment): a basket of 8 to 40 names, a date range, window and step. */
export default function TdaStartForm({ onStarted }: { onStarted: (analysisId: string) => void }) {
  const instruments = useInstruments('active')
  const start = useStartAnalysis()
  const [picked, setPicked] = useState<string[]>([])
  const [range, setRange] = useState(defaultRange)
  const [windowLength, setWindowLength] = useState(60)
  const [step, setStep] = useState(5)
  // One key per submission: a double click or a retry after a lost answer starts one analysis
  const key = useRef(crypto.randomUUID())
  const windowId = useId()
  const stepId = useId()

  const toggle = (id: string) =>
    setPicked((now) => (now.includes(id) ? now.filter((x) => x !== id) : now.length < MAX_NAMES ? [...now, id] : now))

  const selectable = Math.min(instruments.data?.length ?? 0, MAX_NAMES)
  const allPicked = selectable > 0 && picked.length === selectable

  const problems: string[] = []
  if (picked.length < MIN_NAMES) problems.push(`Pick at least ${MIN_NAMES} instruments (${picked.length} picked).`)
  if (!range.from || !range.to || isInverted(range.from, range.to) || range.from === range.to) {
    problems.push('Choose a start date before the end date.')
  }
  if (!(windowLength >= 20)) problems.push('The window needs at least 20 sessions.')
  if (!(step >= 1)) problems.push('The step needs at least 1 session.')

  const submit = () => {
    start.mutate(
      {
        body: { instrument_ids: picked, start: range.from, end: range.to, window_length: windowLength, step },
        key: key.current,
      },
      {
        onSuccess: (accepted) => {
          key.current = crypto.randomUUID()
          onStarted(accepted.id)
        },
      },
    )
  }

  const failure = start.error ? classifyError(start.error) : null

  return (
    <Panel title="New Analysis" subtitle={`${MIN_NAMES} to ${MAX_NAMES} instruments · window and step in sessions`}>
      <div className="flex flex-col gap-4" data-testid="tda-start-form">
        {instruments.isPending ? (
          <Loading what="instruments" />
        ) : instruments.error ? (
          <ErrorNotice message={classifyError(instruments.error).message} />
        ) : (
          <div>
            <div className={LABEL}>
              Basket · {picked.length} of {MAX_NAMES}
            </div>
            <div className="mt-1.5 flex flex-wrap gap-2">
              {instruments.data.length > 0 && (
                <button
                  type="button"
                  onClick={() => setPicked(allPicked ? [] : instruments.data.slice(0, MAX_NAMES).map((i) => i.id))}
                  className="mono rounded border px-3 py-1.5 text-xs font-semibold transition-colors border-[var(--color-accent-strong)] text-[var(--color-accent-strong)] hover:bg-[var(--color-accent)]/12"
                >
                  {allPicked
                    ? 'Clear all'
                    : instruments.data.length > MAX_NAMES
                      ? `Select first ${MAX_NAMES}`
                      : 'Select all'}
                </button>
              )}
              {instruments.data.map((inst) => (
                <button
                  key={inst.id}
                  type="button"
                  aria-pressed={picked.includes(inst.id)}
                  onClick={() => toggle(inst.id)}
                  className={clsx(
                    'mono rounded border px-3 py-1.5 text-xs font-semibold transition-colors',
                    picked.includes(inst.id)
                      ? 'border-[var(--color-accent-strong)] bg-[var(--color-accent)]/12 text-[var(--color-accent-strong)]'
                      : 'border-[var(--color-border-strong)] text-[var(--color-text-secondary)] hover:border-[var(--color-border-strong)]/80',
                  )}
                >
                  {inst.symbol}
                </button>
              ))}
            </div>
          </div>
        )}
        <div className="flex flex-wrap items-end gap-4">
          <DateRange from={range.from} to={range.to} onChange={setRange} />
          <div className="flex flex-col gap-1">
            <label htmlFor={windowId} className={LABEL}>
              Window
            </label>
            <input
              id={windowId}
              type="number"
              min={20}
              className={FIELD}
              value={windowLength}
              onChange={(event) => setWindowLength(event.target.valueAsNumber)}
            />
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor={stepId} className={LABEL}>
              Step
            </label>
            <input
              id={stepId}
              type="number"
              min={1}
              className={FIELD}
              value={step}
              onChange={(event) => setStep(event.target.valueAsNumber)}
            />
          </div>
          <Button icon={Play} onClick={submit} loading={start.isPending} disabled={problems.length > 0}>
            Start Analysis
          </Button>
        </div>
        {problems.length > 0 && <p className="text-xs text-[var(--color-text-muted)]">{problems[0]}</p>}
        {failure &&
          (failure.kind === 'forbidden' ? (
            <Forbidden message={failure.message} />
          ) : (
            <ErrorNotice message={failure.message} />
          ))}
      </div>
    </Panel>
  )
}
