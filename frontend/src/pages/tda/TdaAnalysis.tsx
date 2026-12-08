import clsx from 'clsx'
import { ArrowLeft, ArrowRight, Plus, X } from 'lucide-react'
import { useEffect, useId, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import CorrelationHeatmap from '../../components/charts/CorrelationHeatmap'
import NetworkGraph from '../../components/charts/NetworkGraph'
import PersistenceDiagram from '../../components/charts/PersistenceDiagram'
import PersistenceLandscape from '../../components/charts/PersistenceLandscape'
import ShiftTimeline from '../../components/charts/ShiftTimeline'
import Button from '../../components/forms/Button'
import ExplainThis from '../../components/forms/ExplainThis'
import Select from '../../components/forms/Select'
import Panel from '../../components/layout/Panel'
import PageHeader from '../../components/layout/PageHeader'
import EmptyState from '../../components/status/EmptyState'
import ProgressBar from '../../components/status/ProgressBar'
import RiskBadge, { scoreToLevel } from '../../components/status/RiskBadge'
import { type TdaResult, useDemoStore } from '../../demo/demoState'
import { useCan } from '../../demo/useCan'
import { useRiskAnalysis } from '../../demo/useRiskAnalysis'
import { useDebounced } from '../../hooks/useDebounced'
import {
  COMPLEX_DEBOUNCE_MS,
  useAnalyses,
  useAnalysis,
  useArtifact,
  useComplex,
  useLandscapeAt,
  useSignal,
  useWindows,
} from '../../hooks/useTda'
import {
  type Analysis,
  type Complex,
  type Distance,
    type Signal,
  type TdaWindow,
  type WindowSignal,
  isFinished,
} from '../../services/api/risk'
import { RISK_MODULES } from '../../services/mock/riskModules'
import BettiCurves from './BettiCurves'
import TdaPipelineNav from './TdaPipelineNav'
import TdaStartForm from './TdaStartForm'
import ShiftChart from './ShiftChart'
import { Failure, Loading } from './tdaStates'

const STAGES = [
  { key: 'returns', label: 'Returns' },
  { key: 'correlation', label: 'Rolling Correlation' },
  { key: 'distance', label: 'Distance Matrix' },
  { key: 'complex', label: 'Vietoris–Rips Complex' },
  { key: 'homology', label: 'Persistent Homology' },
  { key: 'landscape', label: 'Persistence Landscape' },
  { key: 'signal', label: 'Topology Risk Signal' },
]

// Display conversions only: the page never computes a statistic (C-FR-16). Each one is labelled
// where it is drawn.

/** The heatmap's own ramp for ρ ≥ 0 (copied from CorrelationHeatmap), a red ramp for ρ < 0. */
function correlationColor(v: number) {
  if (v >= 0) {
    const RAMP_LOW = [242, 245, 248]
    const RAMP_HIGH = [161, 15, 61]
    const t = Math.max(0, Math.min(1, v))
    const [r, g, b] = RAMP_LOW.map((lo, i) => Math.round(lo + t * (RAMP_HIGH[i] - lo)))
    return `rgb(${r},${g},${b})`
  }
  const a = Math.min(1, -v)
  const r = Math.round(255 - 40 * a)
  const gb = Math.round(255 - 170 * a)
  return `rgb(${r},${gb},${gb})`
}

/** The correlation heatmap's ramp, inverted: distance 0 is the hot end. D lies in [0, 2]. */
function distanceColor(v: number) {
  const t = 1 - Math.max(0, Math.min(1, v / 2))
  const r = Math.round(242 + t * (161 - 242))
  const g = Math.round(245 + t * (15 - 245))
  const b = Math.round(248 + t * (61 - 248))
  return `rgb(${r},${g},${b})`
}

/** The largest scale: every correlation distance is at most 2, so nothing is cut there. */
const SCALE_MAX = 2

/** How the service sets an analysis's default ε (ADR 07 D11). */
const DEFAULT_RULE = "the median birth of each window's most persistent loop (H1)"

/** Where a date falls between the analysis start and end, as a percentage of the timeline. */
function positionPct(analysis: Analysis, date: string) {
  const from = Date.parse(analysis.start)
  const to = Date.parse(analysis.end)
  if (!(to > from)) return 100
  return Math.max(0, Math.min(100, ((Date.parse(date) - from) / (to - from)) * 100))
}

/** The latest analysed window, the page's default. */
function defaultWindow(windows: TdaWindow[]) {
  return [...windows].reverse().find((w) => w.skipped_reason === null) ?? windows.at(-1)
}

/** A norm as stored, to 4 significant digits without trailing zeros (0.000119, not 0.0001190). */
const norm = (v: number) => String(Number(v.toPrecision(4)))

function analysisLabel(a: Analysis) {
  const names = a.symbols?.length ?? a.instrument_ids.length
  return `${names} names · ${a.start} to ${a.end} · ${a.status} · started ${a.created_at.slice(0, 16).replace('T', ' ')}`
}

function windowLabel(w: TdaWindow, flagged: boolean) {
  return `#${w.seq} · ${w.start} to ${w.end}${w.skipped_reason ? ' · skipped' : ''}${flagged ? ' · shift flagged' : ''}`
}

function Skipped({ reason }: { reason: string }) {
  return <p className="text-sm text-[var(--color-text-secondary)]">Nothing is stored for this stage: the window was skipped ({reason}).</p>
}

const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/**
 * The filtration scale ε for the whole analysis: the complex, the homology, the landscape and the
 * scores of every window are computed at it. It starts at the analysis default and stays where it
 * was set when the window changes.
 */
function ScaleSlider({
  id,
  value,
  defaultScale,
  kept,
  exploratory,
  onChange,
  onReset,
}: {
  id: string
  value: number
  defaultScale: number
  kept: boolean
  exploratory: boolean
  onChange: (value: number | null) => void
  onReset: () => void
}) {
  return (
    <div className="flex flex-col gap-1" data-testid="scale-slider">
      <label htmlFor={id} className="text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
        Filtration scale ε <span className="mono" data-testid="threshold-value">{value.toFixed(2)}</span>
      </label>
      <input
        id={id}
        type="range"
        min={0}
        max={SCALE_MAX}
        step={0.01}
        value={value}
        onChange={(event) => onChange(event.target.valueAsNumber)}
        className="w-full max-w-md accent-[var(--color-accent)]"
      />
      <p className="text-xs text-[var(--color-text-muted)]" data-testid="threshold-default">
        {kept ? 'Set by you for every window of this analysis. The analysis default is ' : 'The analysis default, '}
        {defaultScale.toFixed(3)}: {DEFAULT_RULE}.
      </p>
      {exploratory && (
        <p className="text-xs text-[var(--color-risk-elevated)]" data-testid="exploratory">
          Exploratory: this ε is neither the analysis default nor 2, the two scales the study reports.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {kept && (
          <Button variant="secondary" size="sm" onClick={onReset}>
            Use the analysis default
          </Button>
        )}
        {value !== SCALE_MAX && (
          <Button variant="secondary" size="sm" onClick={() => onChange(SCALE_MAX)}>
            Use ε = 2 (nothing cut)
          </Button>
        )}
      </div>
    </div>
  )
}

/**
 * How the loops (H1) of the window shown changed from the window before, as the service computed
 * them at ε: the count and total persistence of the loops born by ε, the landscape distance and the
 * flag threshold. It reads the service's flag; it compares nothing itself (C-FR-16).
 */
function WhatChanged({ ws, before }: { ws: WindowSignal | null; before: WindowSignal | null }) {
  if (!ws || ws.loops === null) return null
  const heading = (
    <h4 className="mb-2 text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
      What changed in the loops (H1)
    </h4>
  )
  if (!before || before.loops === null || ws.landscape_distance === null) {
    return (
      <div className="border-t border-[var(--color-border)] pt-3" data-testid="what-changed">
        {heading}
        <p className="text-sm text-[var(--color-text-secondary)]">
          There is no analysed window just before this one, so there is nothing to compare its loops with.
        </p>
      </div>
    )
  }
  const rows = [
    { label: 'Loops born by ε', from: String(before.loops), to: String(ws.loops) },
    { label: 'Their total persistence', from: norm(before.persistence ?? 0), to: norm(ws.persistence ?? 0) },
  ]
  return (
    <div className="border-t border-[var(--color-border)] pt-3" data-testid="what-changed">
      {heading}
      <dl className="grid gap-1.5 text-sm sm:grid-cols-[auto_1fr]">
        {rows.map((r) => (
          <div key={r.label} className="contents">
            <dt className="text-[var(--color-text-muted)]">{r.label}</dt>
            <dd className="mono text-[var(--color-text-primary)]">
              {r.from} → {r.to} <span className="text-xs text-[var(--color-text-muted)]">(window ending {before.window_end} → {ws.window_end})</span>
            </dd>
          </div>
        ))}
        <dt className="text-[var(--color-text-muted)]">Landscape distance</dt>
        <dd className="mono text-[var(--color-text-primary)]">
          {norm(ws.landscape_distance)}{' '}
          <span className="text-xs text-[var(--color-text-muted)]">
            {ws.threshold === null ? '(no flag threshold yet: fewer than 52 earlier distances)' : `(flag threshold ${norm(ws.threshold)})`}
          </span>
        </dd>
      </dl>
      <p className="mt-2 text-sm text-[var(--color-text-secondary)]" data-testid="what-changed-reading">
        {ws.flagged
          ? `The loop structure moved past the flag threshold, so this window is flagged as a regime shift: the way these assets move together reorganised between the windows ending ${before.window_end} and ${ws.window_end}.`
          : ws.threshold === null
            ? 'There are too few earlier windows for a flag threshold yet, so this move is not judged.'
            : 'The loop structure moved less than the flag threshold, so no regime shift is flagged here.'}
        {ws.shift !== null &&
          ` Against the trailing year of window-to-window moves, this one scores ${ws.shift.toFixed(1)} / 100, where 50 is a typical move.`}
      </p>
    </div>
  )
}

/** The complex the service computed at ε: the network, its counts and every loop alive there. */
function ComplexView({ complex, distance }: { complex: Complex; distance: Distance }) {
  const n = complex.symbols.length
  const name = (i: number) => complex.symbols[i] ?? `#${i}`
  return (
    <>
      <div className="flex justify-center">
        <NetworkGraph
          assets={complex.symbols}
          distanceMatrix={distance.distance}
          threshold={complex.scale}
          size={Math.max(320, 24 * n)}
          edges={complex.edges}
          triangles={complex.triangles}
          loops={complex.loops.map((loop) => loop.cycle).filter((cycle) => cycle.length > 0)}
        />
      </div>
      <p className="mt-2 text-center text-xs text-[var(--color-text-muted)]" data-testid="complex-summary">
        At ε = {complex.scale.toFixed(3)}: {count(complex.edges.length, 'edge', 'edges')},{' '}
        {count(complex.triangles.length, 'filled triangle', 'filled triangles')},{' '}
        {count(complex.components, 'component', 'components')} (β0) and {count(complex.loops.length, 'loop', 'loops')} (β1).
      </p>
      {complex.loops.length > 0 ? (
        <ol className="mt-2 flex flex-col gap-1 text-sm text-[var(--color-text-secondary)]" data-testid="loop-list">
          {complex.loops.map((loop, i) => (
            <li key={`${loop.birth}-${loop.death}-${i}`} className="mono">
              <span className="text-[var(--color-risk-high)]">Loop {i + 1}</span>:{' '}
              {loop.cycle.length > 0 ? [...loop.cycle, loop.cycle[0]].map(name).join(' → ') : 'no cycle traced'} · born at{' '}
              {loop.birth.toFixed(3)}, filled in at {loop.death.toFixed(3)}
            </li>
          ))}
        </ol>
      ) : (
        <p className="mt-2 text-center text-sm text-[var(--color-text-secondary)]" data-testid="no-loop">
          No loop is alive at this scale.
        </p>
      )}
      <p className="mt-1 text-xs text-[var(--color-text-muted)]">
        Computed by the risk service from the stored distance matrix. Each loop (H1) is traced through the edge whose
        entry created it; it lives until a triangle fills it in.
      </p>
    </>
  )
}

export default function TdaAnalysis() {
  const navigate = useNavigate()
  const startRiskModule = useDemoStore((s) => s.startRiskModule)
  const completeRiskModule = useDemoStore((s) => s.completeRiskModule)
  const { status, nextPending } = useRiskAnalysis()
  const canStart = useCan('run_tda')
  const sliderId = useId()

  const complete = status.tda === 'complete'
  const [active, setActive] = useState(0)
  const [unlocked, setUnlocked] = useState(complete ? STAGES.length - 1 : 0)
  const [chosenWindow, setChosenWindow] = useState<string | null>(null)
  // A loop of the window shown, drawn in the complex at its own birth; the analysis ε is unchanged.
  const [shownLoop, setShownLoop] = useState<{ windowId: string; index: number } | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  // The analysis and its ε live in the demo store, so the risk pages read the same choice. The
  // scale is null until the user moves the slider: the analysis default is then used.
  const choice = useDemoStore((s) => s.tdaChoice)
  const chooseTdaAnalysis = useDemoStore((s) => s.chooseTdaAnalysis)
  const chooseTdaScale = useDemoStore((s) => s.chooseTdaScale)
  const publishTdaResult = useDemoStore((s) => s.publishTdaResult)
  const epsilon = choice.scale

  const analyses = useAnalyses()
  const list = analyses.data ?? []
  const analysisId = choice.analysisId ?? list[0]?.id
  const analysisRead = useAnalysis(analysisId)
  const analysis = analysisRead.data
  const running = analysis !== null && !isFinished(analysis.status)
  const windowsRead = useWindows(analysisId, running)
  // The markers follow the slider at once; the service is asked once the slider settles. The
  // default needs no wait, so only the user's ε is debounced.
  const debounced = useDebounced(epsilon, COMPLEX_DEBOUNCE_MS)
  const settledEpsilon = epsilon === null ? null : debounced
  const signalRead = useSignal(analysisId, settledEpsilon, running)
  const signal: Signal | null = signalRead.data?.analysis_id === analysisId ? signalRead.data : null

  const windows = windowsRead.data ?? []
  const tw = windows.find((w) => w.id === chosenWindow) ?? defaultWindow(windows)
  const analysed = tw !== undefined && tw.skipped_reason === null
  const distance = useArtifact(analysisId, tw?.id, 'distance', analysed)
  const diagram = useArtifact(analysisId, tw?.id, 'diagram', analysed)
  // The Betti curves are drawn only on the homology stage, so they are read when it opens.
  const betti = useArtifact(analysisId, tw?.id, 'betti', analysed && active === 4)

  const defaultScale = signal?.default_scale ?? null
  const scale = epsilon ?? defaultScale
  const settledScale = settledEpsilon ?? defaultScale
  // The complex is drawn on the complex and homology stages, so it is read while one is open.
  const complex = useComplex(
    analysisId,
    tw?.id,
    settledScale ?? 0,
    analysed && settledScale !== null && (active === 3 || active === 4),
  )
  const loopPair = shownLoop && shownLoop.windowId === tw?.id ? diagram.data?.h1[shownLoop.index] : undefined
  const loopComplex = useComplex(analysisId, tw?.id, loopPair?.[0] ?? 0, analysed && loopPair !== undefined && active === 4)
  const landscape = useLandscapeAt(analysisId, tw?.id, settledScale ?? SCALE_MAX, analysed && settledScale !== null && active === 5)
  const slider =
    signalRead.error ? (
      <Failure error={signalRead.error} onRetry={signalRead.retry} />
    ) : defaultScale === null || scale === null ? (
      <Loading what="the analysis default ε" />
    ) : (
      <ScaleSlider
        id={sliderId}
        value={scale}
        defaultScale={defaultScale}
        kept={epsilon !== null}
        exploratory={signal?.exploratory ?? false}
        onChange={chooseTdaScale}
        onReset={() => chooseTdaScale(null)}
      />
    )
  const complexBody = tw?.skipped_reason ? (
    <Skipped reason={tw.skipped_reason} />
  ) : distance.error ? (
    <Failure error={distance.error} onRetry={distance.retry} />
  ) : complex.error ? (
    <Failure error={complex.error} onRetry={complex.retry} />
  ) : !distance.data || !complex.data ? (
    <Loading what="the complex" />
  ) : (
    <ComplexView complex={complex.data} distance={distance.data} />
  )

  const signalWindows = signal?.windows ?? []
  const ws: WindowSignal | null = tw ? (signalWindows.find((w) => w.window_id === tw.id) ?? null) : null
  const flaggedIds = new Set(signalWindows.filter((w) => w.flagged).map((w) => w.window_id))
  // The latest flag up to the window shown: what the risk pages report as the shift detected.
  const latestFlag = tw ? signalWindows.filter((w) => w.flagged && w.window_end <= tw.end).at(-1) : undefined
  const at = ws ? signalWindows.indexOf(ws) : -1
  // The window before, the one the landscape distance compares with.
  const before = at > 0 ? signalWindows[at - 1] : null
  // The analysed window nearest the one shown that has a loop born by ε, for a window with none.
  const nearestWithLoops =
    at < 0
      ? undefined
      : signalWindows
          .map((w, i) => ({ w, d: Math.abs(i - at) }))
          .filter(({ w }) => (w.loops ?? 0) > 0)
          .sort((a, b) => a.d - b.d)[0]?.w
  const windowSeq = (id: string) => windows.find((w) => w.id === id)?.seq

  // Once the signal stage is reached, the risk pages show this window's result at ε (DL-055).
  const result: TdaResult | null =
    complete && signal && analysis && tw && ws
      ? {
          analysisId: signal.analysis_id,
          scale: signal.scale,
          exploratory: signal.exploratory,
          windowEnd: tw.end,
          score: ws.shift,
          reason: ws.shift_reason,
          flaggedAt: latestFlag?.window_end ?? null,
          flaggedCount: flaggedIds.size,
          windowLength: analysis.window_length,
          analysisLabel: `${analysis.symbols?.length ?? analysis.instrument_ids.length} names, ${analysis.start} to ${analysis.end}`,
          completedAt: analysis.finished_at ?? analysis.created_at,
          loops: ws.loops,
          loopsBefore: before?.loops ?? null,
          distance: ws.landscape_distance,
          threshold: ws.threshold,
        }
      : null
  const resultKey = result && JSON.stringify(result)
  useEffect(() => {
    if (resultKey) publishTdaResult(JSON.parse(resultKey) as TdaResult)
  }, [resultKey, publishTdaResult])

  const next = () => {
    const n = Math.min(STAGES.length - 1, active + 1)
    setActive(n)
    setUnlocked((u) => Math.max(u, n))
    if (n === STAGES.length - 1) completeRiskModule('tda')
    else startRiskModule('tda')
  }

  const pickAnalysis = (id: string) => {
    chooseTdaAnalysis(id)
    setChosenWindow(null)
  }

  const started = (id: string) => {
    setFormOpen(false)
    pickAnalysis(id)
  }

  const headerScore = complete && ws?.shift != null ? ws.shift : null

  return (
    <div className="qs-fade-in flex flex-col gap-6">
      <PageHeader
        title="Topological Market Structure Analysis"
        description="Detecting structural changes in asset relationships"
        breadcrumbs={[{ label: 'Risk', to: '/risk/overview' }, { label: 'TDA Analysis' }]}
        action={headerScore !== null && <RiskBadge level={scoreToLevel(headerScore)} />}
      />

      {analyses.error ? (
        <Failure error={analyses.error} onRetry={analyses.retry} />
      ) : analyses.loading ? (
        <Loading what="analyses" />
      ) : list.length === 0 ? (
        canStart ? (
          <TdaStartForm onStarted={started} />
        ) : (
          <EmptyState title="No analysis has been run yet" description="An analyst, quant or admin starts one on this page." />
        )
      ) : (
        <>
          <div className="qs-panel flex flex-wrap items-end gap-4 rounded p-3">
            <Select
              label="Analysis"
              value={analysisId ?? ''}
              options={list.map((a) => ({ value: a.id, label: analysisLabel(a) }))}
              onChange={pickAnalysis}
            />
            {windows.length > 0 && tw && (
              <Select
                label="Window"
                value={tw.id}
                options={windows.map((w) => ({ value: w.id, label: windowLabel(w, flaggedIds.has(w.id)) }))}
                onChange={(id) => setChosenWindow(id)}
              />
            )}
            {canStart && (
              <Button variant="secondary" icon={formOpen ? X : Plus} onClick={() => setFormOpen((open) => !open)}>
                {formOpen ? 'Close' : 'New Analysis'}
              </Button>
            )}
          </div>
          {canStart && formOpen && <TdaStartForm onStarted={started} />}

          {analysisRead.error ? (
            <Failure error={analysisRead.error} onRetry={analysisRead.retry} />
          ) : !analysis ? (
            <Loading what="the analysis" />
          ) : (
            <>
              {analysis.status === 'failed' && (
                <Panel title="Analysis failed">
                  <p role="status" data-testid="analysis-failed" className="text-sm text-[var(--color-risk-severe)]">
                    {analysis.failure_reason ?? 'The analysis failed without a reason.'}
                  </p>
                </Panel>
              )}
              {running && (
                <Panel title="Analysis running" subtitle={`Status: ${analysis.status}`}>
                  <div className="flex flex-col gap-2" data-testid="analysis-progress">
                    <ProgressBar
                      pct={analysis.windows_total ? (100 * analysis.windows_done) / analysis.windows_total : 0}
                    />
                    <p className="mono text-sm text-[var(--color-text-secondary)]">
                      {analysis.windows_done} / {analysis.windows_total ?? '?'} windows
                    </p>
                    {windows.length === 0 && (
                      <p className="text-xs text-[var(--color-text-muted)]">The stages open once the first window is stored.</p>
                    )}
                  </div>
                </Panel>
              )}
              {windowsRead.error ? (
                <Failure error={windowsRead.error} onRetry={windowsRead.retry} />
              ) : windowsRead.loading ? (
                <Loading what="the windows" />
              ) : (
                tw && (
                  <>
                    {tw.skipped_reason && (
                      <p role="status" data-testid="window-skipped" className="text-sm text-[var(--color-text-secondary)]">
                        Window #{tw.seq} ({tw.start} to {tw.end}) was skipped: {tw.skipped_reason}
                      </p>
                    )}

                    <TdaPipelineNav stages={STAGES} activeIndex={active} unlockedIndex={unlocked} onSelect={setActive} />

                    {active === 0 && (
                      <Panel title="Returns" subtitle="Daily log-returns for the portfolio universe">
                        <p className="mb-4 text-sm text-[var(--color-text-secondary)]">
                          QuantSim begins by computing daily log-returns for each instrument in the portfolio. These return
                          series are the raw input to the topological pipeline — everything downstream is derived from how
                          these returns move together over time.
                        </p>
                        <div className="flex flex-wrap gap-2" data-testid="basket">
                          {(analysis.symbols ?? tw.symbols).map((symbol) => {
                            const dropped = tw.dropped.find((d) => d.symbol === symbol)
                            return (
                              <span
                                key={symbol}
                                title={dropped ? `Dropped from this window: ${dropped.reason}` : undefined}
                                data-dropped={dropped ? 'true' : undefined}
                                className={clsx(
                                  'mono rounded border border-[var(--color-border-strong)] px-2.5 py-1 text-xs text-[var(--color-text-secondary)]',
                                  dropped && 'opacity-40 line-through',
                                )}
                              >
                                {symbol}
                              </span>
                            )
                          })}
                        </div>
                        <div className="mt-5">
                          <Button icon={ArrowRight} onClick={next}>
                            Next: Rolling Correlation
                          </Button>
                        </div>
                      </Panel>
                    )}

                    {active === 1 && (
                      <Panel
                        title="Rolling Correlation"
                        subtitle={`Window: ${analysis.window_length} sessions · Step: ${analysis.step} sessions · ${analysis.start}–${analysis.end}`}
                        action={
                          <ExplainThis>
                            Rolling correlation measures how closely each pair of assets moves together over a moving window
                            of recent trading days. As the window slides forward, the correlation matrix updates — capturing
                            how relationships between assets evolve.
                          </ExplainThis>
                        }
                      >
                        {tw.skipped_reason ? (
                          <Skipped reason={tw.skipped_reason} />
                        ) : distance.error ? (
                          <Failure error={distance.error} onRetry={distance.retry} />
                        ) : !distance.data ? (
                          <Loading what="the correlation" />
                        ) : (
                          <>
                            <CorrelationHeatmap
                              assets={distance.data.symbols}
                              matrix={distance.data.correlation}
                              colorFor={correlationColor}
                            />
                            <p className="mt-2 text-xs text-[var(--color-text-muted)]">
                              ρ derived from the stored distance, ρ = 1 − D²/2
                            </p>
                          </>
                        )}
                        <div className="mt-5">
                          <Button icon={ArrowRight} onClick={next}>
                            Next: Distance Matrix
                          </Button>
                        </div>
                      </Panel>
                    )}

                    {active === 2 && (
                      <Panel
                        title="Distance Matrix"
                        subtitle="Correlation converted to topological distance"
                        action={
                          <ExplainThis>
                            The distance matrix converts correlation into a measure of how far apart two assets are in terms
                            of their behaviour. Highly correlated assets sit close together; assets that move independently
                            sit far apart.
                          </ExplainThis>
                        }
                      >
                        {tw.skipped_reason ? (
                          <Skipped reason={tw.skipped_reason} />
                        ) : distance.error ? (
                          <Failure error={distance.error} onRetry={distance.retry} />
                        ) : !distance.data ? (
                          <Loading what="the distance matrix" />
                        ) : (
                          <CorrelationHeatmap
                            assets={distance.data.symbols}
                            matrix={distance.data.distance}
                            // Same single-hue sequential ramp as the correlation heatmap, just
                            // inverted: distance 0 (assets sitting on top of each other) is the
                            // hot end, and far apart fades to near-white.
                            colorFor={distanceColor}
                          />
                        )}
                        <div className="mt-5">
                          <Button icon={ArrowRight} onClick={next}>
                            Build Complex
                          </Button>
                        </div>
                      </Panel>
                    )}

                    {active === 3 && (
                      <Panel
                        title="Vietoris–Rips Complex"
                        subtitle="Assets connected when their distance is at most the scale ε"
                        action={
                          <ExplainThis>
                            QuantSim connects assets whose topological distance is at most the scale ε, forming a network;
                            three assets all within ε of each other fill a triangle. As ε grows, more connections appear —
                            dense, tightly-connected networks indicate a market that is moving as one, reducing
                            diversification. A loop (H1) is a ring of assets not yet filled in by triangles.
                          </ExplainThis>
                        }
                      >
                        <div className="mb-4">{slider}</div>
                        {complexBody}
                        <div className="mt-5">
                          <Button icon={ArrowRight} onClick={next}>
                            Compute Persistent Homology
                          </Button>
                        </div>
                      </Panel>
                    )}

                    {active === 4 && (
                      <Panel
                        title="Persistence Diagram"
                        subtitle="Birth and death of topological features across distance thresholds"
                        action={
                          <ExplainThis>
                            As the connection threshold grows, topological features — connected clusters (H0) and loops (H1)
                            — appear ("birth") and later merge or close ("death"). Points far from the diagonal represent
                            persistent, structurally significant features rather than noise.
                          </ExplainThis>
                        }
                      >
                        <div className="mb-4">{slider}</div>
                        {tw.skipped_reason ? (
                          <Skipped reason={tw.skipped_reason} />
                        ) : diagram.error ? (
                          <Failure error={diagram.error} onRetry={diagram.retry} />
                        ) : !diagram.data || diagram.data.window_id !== tw.id ? (
                          <Loading what="the persistence diagram" />
                        ) : (
                          <div className="grid gap-6 lg:grid-cols-2">
                            <div data-testid="homology-complex">
                              <h4 className="mb-2 text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
                                Loops alive at ε
                              </h4>
                              {complexBody}
                            </div>
                            <div>
                              <div className="flex justify-center">
                                <PersistenceDiagram
                                  points={[
                                    ...diagram.data.h0.map(([birth, death]) => ({ birth, death, dim: 0 as const })),
                                    ...diagram.data.h1.map(([birth, death]) => ({ birth, death, dim: 1 as const })),
                                  ]}
                                  epsilon={scale ?? undefined}
                                />
                              </div>
                              <p className="mt-2 text-center text-xs text-[var(--color-text-muted)]" data-testid="diagram-counts">
                                {diagram.data.h0.length} components (H0) and {diagram.data.h1.length} loops (H1), plus{' '}
                                {diagram.data.h0_essential} component that never dies
                              </p>
                              {scale !== null &&
                                (() => {
                                  const reached = diagram.data.h1.filter(([birth]) => birth <= scale)
                                  const alive = reached.filter(([, death]) => death > scale).length
                                  const late = diagram.data.h1.length - reached.length
                                  return (
                                    <p className="mt-1 text-center text-sm text-[var(--color-text-secondary)]" data-testid="homology-at-epsilon">
                                      Stopped at ε = {scale.toFixed(3)}: {count(reached.length, 'loop is', 'loops are')} born,{' '}
                                      {alive} still alive there; {count(late, 'loop is', 'loops are')} born after ε and not reached.
                                    </p>
                                  )
                                })()}
                              <p className="mt-1 text-center text-xs text-[var(--color-text-muted)]">
                                The homology of the filtration stopped at ε, the stored diagram cut there as the service
                                does: a feature still alive at ε is ringed and drawn at death ε; one born after ε is faded.
                              </p>
                            </div>
                          </div>
                        )}
                        {!tw.skipped_reason && diagram.data && diagram.data.window_id === tw.id && (
                          <div className="mt-5" data-testid="loop-table">
                            <h4 className="mb-2 text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
                              Loops (H1) in this window
                            </h4>
                            {diagram.data.h1.length === 0 ? (
                              <div className="flex flex-col items-start gap-2" data-testid="no-h1">
                                <p className="text-sm text-[var(--color-text-secondary)]">
                                  No loop forms in this window at any scale, so its diagram has only components (H0) and its
                                  landscape is flat. A loop is a ring of assets each tied to the next but not all to one
                                  another; this window's assets never form one before they all join up.
                                </p>
                                {nearestWithLoops && nearestWithLoops.window_id !== tw.id && (
                                  <Button variant="secondary" size="sm" onClick={() => setChosenWindow(nearestWithLoops.window_id)}>
                                    Go to window #{windowSeq(nearestWithLoops.window_id)}, which has loops at this ε
                                  </Button>
                                )}
                              </div>
                            ) : (
                              <table className="w-full text-left text-xs">
                                <thead className="text-[var(--color-text-muted)]">
                                  <tr>
                                    <th className="py-1.5 pr-3 font-medium">Loop</th>
                                    <th className="py-1.5 pr-3 font-medium">Born at</th>
                                    <th className="py-1.5 pr-3 font-medium">Filled in at</th>
                                    <th className="py-1.5 pr-3 font-medium">At ε</th>
                                    <th className="py-1.5 font-medium" />
                                  </tr>
                                </thead>
                                <tbody>
                                  {diagram.data.h1.map(([birth, death], i) => (
                                    <tr key={`${birth}-${death}-${i}`} className="border-t border-[var(--color-border)]" data-testid="loop-row">
                                      <td className="py-1.5 pr-3 text-[var(--color-risk-high)]">Loop {i + 1}</td>
                                      <td className="mono py-1.5 pr-3">{birth.toFixed(3)}</td>
                                      <td className="mono py-1.5 pr-3">{death.toFixed(3)}</td>
                                      <td className="py-1.5 pr-3 text-[var(--color-text-secondary)]">
                                        {scale === null
                                          ? '—'
                                          : birth > scale
                                            ? 'born after ε, not reached'
                                            : death > scale
                                              ? 'alive at ε'
                                              : 'born and filled in by ε'}
                                      </td>
                                      <td className="py-1.5 text-right">
                                        <Button variant="secondary" size="sm" onClick={() => setShownLoop({ windowId: tw.id, index: i })}>
                                          Show loop {i + 1}
                                        </Button>
                                      </td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            )}
                            {loopPair && (
                              <div className="mt-3 rounded border border-[var(--color-border)] p-3" data-testid="loop-view">
                                <p className="mb-2 text-xs text-[var(--color-text-muted)]">
                                  Loop {(shownLoop?.index ?? 0) + 1} drawn in the complex at its own birth, {loopPair[0].toFixed(3)},
                                  where it first appears; it is filled in at {loopPair[1].toFixed(3)}. The analysis ε stays at{' '}
                                  {(scale ?? 0).toFixed(3)}.
                                </p>
                                {loopComplex.error ? (
                                  <Failure error={loopComplex.error} onRetry={loopComplex.retry} />
                                ) : !loopComplex.data || !distance.data ? (
                                  <Loading what="the loop" />
                                ) : (
                                  <ComplexView complex={loopComplex.data} distance={distance.data} />
                                )}
                              </div>
                            )}
                          </div>
                        )}
                        {!tw.skipped_reason && (
                          <div className="mt-5" data-testid="betti-section">
                            <h4 className="mb-2 text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
                              Betti curves
                            </h4>
                            {betti.error ? (
                              <Failure error={betti.error} onRetry={betti.retry} />
                            ) : !betti.data ? (
                              <Loading what="the Betti curves" />
                            ) : betti.data.grid.length === 0 ? (
                              <p className="text-sm text-[var(--color-text-secondary)]" data-testid="betti-empty">
                                No Betti curve is stored for this window.
                              </p>
                            ) : (
                              <>
                                <BettiCurves
                                  grid={betti.data.grid}
                                  beta0={betti.data.beta0}
                                  beta1={betti.data.beta1}
                                  epsilon={scale ?? undefined}
                                />
                                <p className="mt-2 text-xs text-[var(--color-text-muted)]">
                                  As stored: the number of components (β0) and loops (β1) alive at each of the{' '}
                                  {betti.data.grid.length} filtration values.
                                </p>
                              </>
                            )}
                          </div>
                        )}
                        <div className="mt-5">
                          <Button icon={ArrowRight} onClick={next}>
                            Generate Persistence Landscape
                          </Button>
                        </div>
                      </Panel>
                    )}

                    {active === 5 && (
                      <Panel
                        title="Persistence Landscape"
                        subtitle="Persistence diagram summarized as a functional curve"
                        action={
                          <ExplainThis>
                            The persistence landscape transforms the diagram's scattered points into smooth, comparable
                            curves. This makes it possible to track how the market's topological structure changes over time
                            and to feed that signal into a risk score.
                          </ExplainThis>
                        }
                      >
                        <div className="mb-4">{slider}</div>
                        {tw.skipped_reason ? (
                          <Skipped reason={tw.skipped_reason} />
                        ) : landscape.error ? (
                          <Failure error={landscape.error} onRetry={landscape.retry} />
                        ) : !landscape.data ? (
                          <Loading what="the landscape" />
                        ) : landscape.data.l1 === 0 ? (
                          <p className="text-sm text-[var(--color-text-secondary)]" data-testid="landscape-empty">
                            Flat: no loop of this window is born by ε = {(settledScale ?? 0).toFixed(3)}, so every level of
                            its landscape is zero. Raise ε to let loops in.
                          </p>
                        ) : (
                          (() => {
                            const peak = Math.max(0, ...landscape.data.levels.flat())
                            const divisor = peak > 0 ? peak : 1
                            const { grid } = landscape.data
                            const lo = grid[0] ?? 0
                            const span = (grid.at(-1) ?? 1) - lo || 1
                            return (
                              <>
                                <PersistenceLandscape
                                  curves={landscape.data.levels.map((level) => level.map((v) => v / divisor))}
                                  marker={scale === null ? undefined : { at: (scale - lo) / span, label: `ε = ${scale.toFixed(2)}` }}
                                />
                                <p className="mt-2 text-xs text-[var(--color-text-muted)]">
                                  Scaled for display: every level divided by this window's maximum ({norm(peak)}). λ5 reuses
                                  λ1's colour.
                                </p>
                                <p className="mono mt-1 text-sm text-[var(--color-text-secondary)]" data-testid="landscape-norms">
                                  L1 {norm(landscape.data.l1)} · L2 {norm(landscape.data.l2)}
                                </p>
                                <p className="text-xs text-[var(--color-text-muted)]">
                                  Computed by the risk service from the diagram cut at ε ={' '}
                                  {(settledScale ?? SCALE_MAX).toFixed(3)}: each loop's tent closes at ε at the latest.
                                </p>
                              </>
                            )
                          })()
                        )}
                        <div className="mt-5">
                          <Button icon={ArrowRight} onClick={next}>
                            View Topology Signal
                          </Button>
                        </div>
                      </Panel>
                    )}

                    {active === 6 && (
                      <>
                        <Panel
                          title="Topology Signal"
                          subtitle={signal ? `Every window computed at ε = ${signal.scale.toFixed(3)}` : undefined}
                          action={
                            <ExplainThis>
                              The regime-shift score asks how far this window's persistence landscape moved from the
                              window before, against the moves of the trailing year: 50 is a typical move, near 100 an
                              unusually large one. A window is flagged when its move clears the analysis's threshold.
                            </ExplainThis>
                          }
                        >
                          <div className="mb-4">{slider}</div>
                          {signalRead.error ? null : !signal ? (
                            <Loading what="the signal" />
                          ) : (
                            <>
                              <div className="flex flex-col items-center gap-2 py-4">
                                <span className="text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
                                  Regime shift · window ending {tw.end}
                                </span>
                                {ws?.shift != null ? (
                                  <>
                                    <span className="mono text-5xl font-bold text-[var(--color-text-primary)]" data-testid="score">
                                      {ws.shift.toFixed(1)}
                                      <span className="text-xl text-[var(--color-text-muted)]"> / 100</span>
                                    </span>
                                    <RiskBadge level={scoreToLevel(ws.shift)} size="lg" />
                                  </>
                                ) : (
                                  <span className="text-sm text-[var(--color-text-secondary)]" data-testid="score-reason">
                                    No regime-shift score for this window: {ws?.shift_reason ?? tw.skipped_reason ?? 'none computed'}
                                  </span>
                                )}
                                <span className="mt-1 text-sm text-[var(--color-text-secondary)]" data-testid="flag-sentence">
                                  {ws?.flagged
                                    ? 'This window is flagged as a regime shift at this ε'
                                    : 'This window is not flagged as a regime shift at this ε'}
                                </span>
                                {ws?.landscape_distance != null && (
                                  <span className="mono text-xs text-[var(--color-text-muted)]" data-testid="landscape-distance">
                                    Landscape distance {norm(ws.landscape_distance)}
                                    {ws.threshold != null && ` · flag threshold ${norm(ws.threshold)}`}
                                  </span>
                                )}
                              </div>
                              <div
                                className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--color-border)] pt-3"
                                data-testid="complexity"
                              >
                                <div className="flex flex-col">
                                  <span className="text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
                                    Topological complexity
                                  </span>
                                  <span className="text-xs text-[var(--color-text-muted)]">
                                    Read inverted: in the validation study, higher complexity went with calmer markets after.
                                  </span>
                                </div>
                                {ws?.complexity != null ? (
                                  <div className="flex items-center gap-3">
                                    <span className="mono text-lg font-semibold text-[var(--color-text-primary)]">
                                      {ws.complexity.toFixed(1)}
                                      <span className="text-xs text-[var(--color-text-muted)]"> / 100</span>
                                    </span>
                                    <RiskBadge level={scoreToLevel(100 - ws.complexity)} size="sm" />
                                  </div>
                                ) : (
                                  <span className="text-sm text-[var(--color-text-secondary)]">
                                    No score: {ws?.complexity_reason ?? tw.skipped_reason ?? 'none computed'}
                                  </span>
                                )}
                              </div>
                              <WhatChanged ws={ws} before={before} />
                              <div className="mt-4">
                                <h4 className="mb-2 text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
                                  Every window at ε
                                </h4>
                                <ShiftChart windows={signalWindows} selected={tw.id} onSelect={setChosenWindow} />
                                <p className="mt-1 text-xs text-[var(--color-text-muted)]">
                                  As the risk service computed them at ε. Each triangle is a window flagged as a regime shift;
                                  the dashed line is the window shown. Click a window to show it.
                                </p>
                              </div>
                              {latestFlag ? (
                                <div className="mt-4">
                                  <ShiftTimeline
                                    shiftLabel={`Regime shift ${latestFlag.window_end}`}
                                    shiftPositionPct={positionPct(analysis, latestFlag.window_end)}
                                  />
                                  <p className="text-xs text-[var(--color-text-muted)]">
                                    The marker is the latest window flagged at this ε up to the one shown, placed between the
                                    analysis start ({analysis.start}) and end ({analysis.end}).{' '}
                                    {count(flaggedIds.size, 'window is', 'windows are')} flagged in all.
                                  </p>
                                  {latestFlag.window_id !== tw.id && (
                                    <Button variant="secondary" size="sm" onClick={() => setChosenWindow(latestFlag.window_id)}>
                                      Show the flagged window #{windowSeq(latestFlag.window_id)}
                                    </Button>
                                  )}
                                </div>
                              ) : (
                                <p className="mt-4 text-sm text-[var(--color-text-secondary)]" data-testid="no-transition">
                                  No regime shift flagged at this ε up to this window
                                </p>
                              )}
                              <p className="mt-3 text-xs text-[var(--color-text-muted)]" data-testid="published-note">
                                The Risk Analysis and Risk Hub pages show this window's regime-shift score at this ε.
                              </p>
                            </>
                          )}
                        </Panel>
                        <div className="flex flex-wrap justify-end gap-3">
                          {nextPending && (
                            <Button variant="secondary" icon={ArrowRight} onClick={() => navigate(RISK_MODULES[nextPending].route)}>
                              Next: {RISK_MODULES[nextPending].title}
                            </Button>
                          )}
                          <Button icon={ArrowLeft} onClick={() => navigate('/risk/overview')}>
                            Back to Risk Analysis
                          </Button>
                        </div>
                      </>
                    )}
                  </>
                )
              )}
            </>
          )}
        </>
      )}
    </div>
  )
}
