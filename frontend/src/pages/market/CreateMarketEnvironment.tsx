import clsx from 'clsx'
import { ArrowRight } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import CandlestickChart from '../../components/charts/CandlestickChart'
import Button from '../../components/forms/Button'
import DateRange from '../../components/forms/DateRange'
import { isInverted } from '../../components/forms/dateWindow'
import Panel from '../../components/layout/Panel'
import PageHeader from '../../components/layout/PageHeader'
import EmptyState from '../../components/status/EmptyState'
import { useDemoStore } from '../../demo/demoState'
import { useNotifications } from '../../demo/notifications'
import { useCreateEnvironment } from '../../hooks/useCreateEnvironment'
import { type Candle, type MarketInstrument, getCandles, getLatestSession, listInstruments } from '../../services/api/market'
import type { MarketEnvironment } from '../../types'
import { errorMessage } from '../auth/authShared'

// The default data window (the end moves to the latest stored session), basket and starting selection: what the page shows is what
// is saved
const UNIVERSE = 'US Technology Basket'
const DEFAULT_START = '2025-01-01'
// Used only when no selected instrument reports a latest session
const DEFAULT_END = '2026-06-30'
/** Below this many days some models have too few returns to calibrate. */
const SHORT_WINDOW_DAYS = 365
const DEFAULT_SELECTION = ['AAPL', 'MSFT', 'NVDA', 'AMZN', 'GOOGL']

type Preview = { symbol: string; candles: Candle[] } | { symbol: string; error: string }

/** A simulation run takes at most this many instruments. */
const MAX_SELECT_ALL = 40

const allSelected = (instruments: MarketInstrument[], selected: string[]) =>
  instruments.slice(0, MAX_SELECT_ALL).every((i) => selected.includes(i.symbol))

export default function CreateMarketEnvironment() {
  const navigate = useNavigate()
  const advanceTo = useDemoStore((s) => s.advanceTo)
  const setActiveEnvironment = useDemoStore((s) => s.setActiveEnvironment)
  const push = useNotifications((s) => s.push)
  const { mutateAsync: createEnvironment } = useCreateEnvironment()
  const [type, setType] = useState<MarketEnvironment['type']>('Synthetic Market')
  const [instruments, setInstruments] = useState<MarketInstrument[] | null>(null)
  const [failure, setFailure] = useState<string | null>(null)
  const [selected, setSelected] = useState<string[]>([])
  const [preview, setPreview] = useState<Preview | null>(null)
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    let cancelled = false
    listInstruments('active')
      .then((rows) => {
        if (cancelled) return
        setInstruments(rows)
        const known = new Set(rows.map((r) => r.symbol))
        setSelected(DEFAULT_SELECTION.filter((s) => known.has(s)))
      })
      .catch((error: unknown) => !cancelled && setFailure(errorMessage(error)))
    return () => {
      cancelled = true
    }
  }, [])

  const toggle = (sym: string) => {
    setSelected((s) => (s.includes(sym) ? s.filter((x) => x !== sym) : [...s, sym]))
  }

  // The latest stored session of each selected instrument; null when it cannot be told
  const [sessions, setSessions] = useState<Record<string, string | null>>({})
  const selectedIds = (instruments ?? []).filter((i) => selected.includes(i.symbol)).map((i) => i.id)
  const unknownIds = selectedIds.filter((id) => sessions[id] === undefined).join()
  useEffect(() => {
    if (!unknownIds) return
    let cancelled = false
    void Promise.all(
      unknownIds.split(',').map(async (id) => [id, await getLatestSession(id).catch(() => null)] as const),
    ).then((found) => !cancelled && setSessions((known) => ({ ...known, ...Object.fromEntries(found) })))
    return () => {
      cancelled = true
    }
  }, [unknownIds])

  // The window ends where the least up to date selected instrument ends, unless the user chose
  const latest = selectedIds.flatMap((id) => sessions[id] ?? []).sort()[0]
  const [chosen, setChosen] = useState<{ from?: string; to?: string }>({})
  const start = chosen.from ?? DEFAULT_START
  const end = chosen.to ?? latest ?? DEFAULT_END
  const validWindow = start !== '' && end !== '' && start !== end && !isInverted(start, end)
  const shortWindow = validWindow && (Date.parse(end) - Date.parse(start)) / 86_400_000 < SHORT_WINDOW_DAYS

  // The preview is the picked instrument's series over the data window, else the first selected one's
  const [picked, setPicked] = useState<string | undefined>(undefined)
  const previewed = picked && selected.includes(picked) ? picked : selected[0]
  const reference = instruments?.find((i) => i.symbol === previewed)
  const referenceId = reference?.id
  const referenceSymbol = reference?.symbol
  useEffect(() => {
    if (!referenceId || !referenceSymbol || !validWindow) return
    let cancelled = false
    getCandles(referenceId, start, end)
      .then((candles) => !cancelled && setPreview({ symbol: referenceSymbol, candles }))
      .catch((error: unknown) => !cancelled && setPreview({ symbol: referenceSymbol, error: errorMessage(error) }))
    return () => {
      cancelled = true
    }
  }, [referenceId, referenceSymbol, start, end, validWindow])

  const shown = preview && preview.symbol === referenceSymbol ? preview : null
  let chart
  if (!reference) {
    chart = <EmptyState title="No instrument selected" description="Select at least one instrument for the universe." />
  } else if (!shown) {
    chart = <p className="text-sm text-[var(--color-text-muted)]">Loading…</p>
  } else if ('error' in shown) {
    chart = <p role="alert" className="text-sm text-[var(--color-risk-severe)]">{shown.error}</p>
  } else if (shown.candles.length === 0) {
    chart = <EmptyState title="No observations in this window" description={`${shown.symbol} has no ingested sessions between ${start} and ${end}.`} />
  } else {
    chart = <CandlestickChart candles={shown.candles} height={180} />
  }

  const create = async () => {
    const ids = (instruments ?? []).filter((i) => selected.includes(i.symbol)).map((i) => i.id)
    setSaving(true)
    try {
      const environment = await createEnvironment({
        name: UNIVERSE,
        type,
        universe: UNIVERSE,
        instrumentIds: ids,
        start,
        end,
        frequency: 'Daily',
      })
      setActiveEnvironment(environment.id)
      advanceTo('MARKET_SELECTED')
      navigate('/simulation/configure')
    } catch (error) {
      push(errorMessage(error), 'warning')
      setSaving(false)
    }
  }

  return (
    <div className="qs-fade-in flex flex-col gap-6">
      <PageHeader
        eyebrow="Step 1 of 8 — Market"
        title="Create Market Environment"
        description="Choose a historical replay or a synthetic market to run your simulation inside."
        breadcrumbs={[{ label: 'Market Environments', to: '/market/environments' }, { label: 'New' }]}
      />

      <Panel title="Market Type">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {(['Historical Replay', 'Synthetic Market'] as const).map((t) => (
            <button
              key={t}
              onClick={() => setType(t)}
              className={clsx(
                'rounded border p-4 text-left transition-colors',
                type === t ? 'border-[var(--color-accent-strong)] bg-[var(--color-accent)]/8' : 'border-[var(--color-border-strong)] hover:border-[var(--color-border-strong)]/80',
              )}
            >
              <div className={clsx('text-sm font-semibold', type === t ? 'text-[var(--color-accent-strong)]' : 'text-[var(--color-text-primary)]')}>{t}</div>
              <div className="mt-1 text-xs text-[var(--color-text-muted)]">
                {t === 'Historical Replay'
                  ? 'Replay recorded market data over a fixed historical window.'
                  : 'Generate a synthetic market calibrated to historical statistics.'}
              </div>
            </button>
          ))}
        </div>
      </Panel>

      <Panel title="Universe" subtitle={UNIVERSE}>
        {failure ? (
          <p role="alert" className="text-sm text-[var(--color-risk-severe)]">{failure}</p>
        ) : instruments === null ? (
          <p className="text-sm text-[var(--color-text-muted)]">Loading instruments…</p>
        ) : instruments.length === 0 ? (
          <EmptyState title="No instruments yet" description="An administrator adds instruments through the market API." />
        ) : (
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() =>
                setSelected(allSelected(instruments, selected) ? [] : instruments.slice(0, MAX_SELECT_ALL).map((i) => i.symbol))
              }
              className="mono rounded border px-3 py-1.5 text-xs font-semibold transition-colors border-[var(--color-accent-strong)] text-[var(--color-accent-strong)] hover:bg-[var(--color-accent)]/12"
            >
              {allSelected(instruments, selected)
                ? 'Clear all'
                : instruments.length > MAX_SELECT_ALL
                  ? `Select first ${MAX_SELECT_ALL}`
                  : 'Select all'}
            </button>
            {instruments.map((inst) => (
              <button
                key={inst.symbol}
                onClick={() => toggle(inst.symbol)}
                className={clsx(
                  'mono rounded border px-3 py-1.5 text-xs font-semibold transition-colors',
                  selected.includes(inst.symbol)
                    ? 'border-[var(--color-accent-strong)] bg-[var(--color-accent)]/12 text-[var(--color-accent-strong)]'
                    : 'border-[var(--color-border-strong)] text-[var(--color-text-secondary)] hover:border-[var(--color-border-strong)]/80',
                )}
              >
                {inst.symbol}
              </button>
            ))}
          </div>
        )}
      </Panel>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Panel title="Data Window">
          <div className="mb-3 flex flex-col gap-2">
            <DateRange from={start} to={end} latest={latest} onChange={(range) => setChosen({ from: range.from, to: range.to })} />
            {latest && <p className="text-xs text-[var(--color-text-muted)]">Data for the selected instruments runs to {latest}.</p>}
            {latest && end > latest && (
              <p role="alert" className="text-xs text-[var(--color-risk-severe)]">There is no data after {latest} for every selected instrument.</p>
            )}
            {shortWindow && (
              <p role="alert" className="text-xs text-[var(--color-risk-severe)]">Under a year of data: some models may refuse to calibrate.</p>
            )}
          </div>
          <dl className="grid grid-cols-2 gap-3 text-sm">
            <div>
              <dt className="text-xs text-[var(--color-text-muted)]">Frequency</dt>
              <dd className="mt-0.5 text-[var(--color-text-primary)]">Daily</dd>
            </div>
            <div>
              <dt className="text-xs text-[var(--color-text-muted)]">Universe</dt>
              <dd className="mt-0.5 text-[var(--color-text-primary)]">{UNIVERSE}</dd>
            </div>
          </dl>
        </Panel>
        <Panel
          title="Preview"
          subtitle={`${referenceSymbol ?? '—'} — reference series`}
          action={
            selected.length > 1 ? (
              <select
                aria-label="Preview instrument"
                data-testid="preview-instrument"
                className="rounded border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-xs"
                value={previewed}
                onChange={(e) => setPicked(e.target.value)}
              >
                {selected.map((symbol) => (
                  <option key={symbol} value={symbol}>
                    {symbol}
                  </option>
                ))}
              </select>
            ) : undefined
          }
        >
          {chart}
        </Panel>
      </div>

      <div className="flex justify-end">
        <Button icon={ArrowRight} disabled={saving || selected.length === 0 || unknownIds !== '' || !validWindow} onClick={() => void create()}>
          Continue to Simulation
        </Button>
      </div>
    </div>
  )
}
