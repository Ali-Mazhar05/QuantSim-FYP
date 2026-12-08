import clsx from 'clsx'
import { ArrowLeft, ArrowRight, Plus, X } from 'lucide-react'
import { useId, useState } from 'react'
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
import { useDemoStore } from '../../demo/demoState'
import { useCan } from '../../demo/useCan'
import { useRiskAnalysis } from '../../demo/useRiskAnalysis'
import { useDebounced } from '../../hooks/useDebounced'
import {
  COMPLEX_DEBOUNCE_MS,
  useAnalyses,
  useAnalysis,
  useArtifact,
  useComplex,
  useScores,
  useTransitions,
  useWindows,
} from '../../hooks/useTda'
import {
  type Analysis,
  type Complex,
  type Diagram,
  type Distance,
  type Landscape,
  type TdaWindow,
  type Transition,
  isFinished,
} from '../../services/api/risk'
import { RISK_MODULES } from '../../services/mock/riskModules'
import BettiCurves from './BettiCurves'
import TdaPipelineNav from './TdaPipelineNav'
import TdaStartForm from './TdaStartForm'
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

/** The default scale ε of a window: the birth of the most persistent H1 pair, else the median finite H0 death. */
function defaultThreshold(diagram: Diagram): { value: number; rule: string } {
  if (diagram.h1.length > 0) {
    const [birth] = diagram.h1.reduce((best, pair) => (pair[1] - pair[0] > best[1] - best[0] ? pair : best))
    return { value: birth, rule: 'the birth of the most persistent loop (H1)' }
  }
  const deaths = diagram.h0.map((pair) => pair[1]).sort((a, b) => a - b)
  if (deaths.length === 0) return { value: 0, rule: 'no finite pair in this window' }
  const mid = Math.floor(deaths.length / 2)
  const median = deaths.length % 2 ? deaths[mid] : (deaths[mid - 1] + deaths[mid]) / 2
  return { value: median, rule: 'the median death of the finite components (H0), as this window has no loop' }
}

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

function windowLabel(w: TdaWindow) {
  return `#${w.seq} · ${w.start} to ${w.end}${w.skipped_reason ? ' · skipped' : ''}`
}

function Skipped({ reason }: { reason: string }) {
  return <p className="text-sm text-[var(--color-text-secondary)]">Nothing is stored for this stage: the window was skipped ({reason}).</p>
}

const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`

/**
 * The filtration scale ε, shared by the complex, homology and landscape stages. It starts at the
 * window's default and, once moved, stays where it was set when the window changes.
 */
function ScaleSlider({
  id,
  value,
  base,
  kept,
  onChange,
  onReset,
}: {
  id: string
  value: number
  base: { value: number; rule: string }
  kept: boolean
  onChange: (value: number) => void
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
        max={2}
        step={0.01}
        value={value}
        onChange={(event) => onChange(event.target.valueAsNumber)}
        className="w-full max-w-md accent-[var(--color-accent)]"
      />
      <p className="text-xs text-[var(--color-text-muted)]" data-testid="threshold-default">
        {kept ? `Set by you, and kept across windows. This window's default is ` : 'Starts at '}
        {base.value.toFixed(3)}: {base.rule}.
      </p>
      {kept && (
        <div>
          <Button variant="secondary" onClick={onReset}>
            Use this window's default
          </Button>
        </div>
      )}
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

/** λ1 to λ5 as stored, read at the grid point nearest ε (a lookup, not a calculation). */
function landscapeAt(landscape: Landscape, epsilon: number) {
  const { grid } = landscape
  let at = 0
  for (let i = 1; i < grid.length; i += 1) if (Math.abs(grid[i] - epsilon) < Math.abs(grid[at] - epsilon)) at = i
  return { point: grid[at] ?? 0, values: landscape.levels.map((level) => level[at] ?? 0) }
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
  const [chosenAnalysis, setChosenAnalysis] = useState<string | null>(null)
  const [chosenWindow, setChosenWindow] = useState<string | null>(null)
  // null until the user moves the slider: each window then starts at its own default
  const [epsilon, setEpsilon] = useState<number | null>(null)
  const [formOpen, setFormOpen] = useState(false)

  const analyses = useAnalyses()
  const list = analyses.data ?? []
  const analysisId = chosenAnalysis ?? list[0]?.id
  const analysisRead = useAnalysis(analysisId)
  const analysis = analysisRead.data
  const running = analysis !== null && !isFinished(analysis.status)
  const windowsRead = useWindows(analysisId, running)
  const scoresRead = useScores(analysisId, running)
  const transitionsRead = useTransitions(analysisId, running)

  const windows = windowsRead.data ?? []
  const tw = windows.find((w) => w.id === chosenWindow) ?? defaultWindow(windows)
  const analysed = tw !== undefined && tw.skipped_reason === null
  const distance = useArtifact(analysisId, tw?.id, 'distance', analysed)
  const diagram = useArtifact(analysisId, tw?.id, 'diagram', analysed)
  const landscape = useArtifact(analysisId, tw?.id, 'landscape', analysed)
  // The Betti curves are drawn only on the homology stage, so they are read when it opens.
  const betti = useArtifact(analysisId, tw?.id, 'betti', analysed && active === 4)

  const base = diagram.data && diagram.data.window_id === tw?.id ? defaultThreshold(diagram.data) : null
  const scale = epsilon ?? base?.value ?? null
  // The markers follow the slider at once; the complex is read once the slider settles. A
  // window's default needs no wait, so only the user's ε is debounced.
  const settledEpsilon = useDebounced(epsilon, COMPLEX_DEBOUNCE_MS)
  const complexScale = settledEpsilon ?? base?.value ?? null
  // The complex is drawn on the complex and homology stages, so it is read while one is open.
  const complex = useComplex(
    analysisId,
    tw?.id,
    complexScale ?? 0,
    analysed && complexScale !== null && (active === 3 || active === 4),
  )
  const slider = base && scale !== null && (
    <ScaleSlider
      id={sliderId}
      value={scale}
      base={base}
      kept={epsilon !== null}
      onChange={setEpsilon}
      onReset={() => setEpsilon(null)}
    />
  )
  const complexBody = tw?.skipped_reason ? (
    <Skipped reason={tw.skipped_reason} />
  ) : distance.error ? (
    <Failure error={distance.error} onRetry={distance.retry} />
  ) : diagram.error ? (
    <Failure error={diagram.error} onRetry={diagram.retry} />
  ) : complex.error ? (
    <Failure error={complex.error} onRetry={complex.retry} />
  ) : !distance.data || !complex.data ? (
    <Loading what="the complex" />
  ) : (
    <ComplexView complex={complex.data} distance={distance.data} />
  )

  const score = tw ? (scoresRead.data?.find((s) => s.window_id === tw.id) ?? null) : null
  const flagged = (transitionsRead.data ?? []).filter((t) => t.flagged)
  const latestFlag: Transition | undefined = flagged.at(-1)
  const windowFlagged = tw !== undefined && flagged.some((t) => t.window_id === tw.id)

  const next = () => {
    const n = Math.min(STAGES.length - 1, active + 1)
    setActive(n)
    setUnlocked((u) => Math.max(u, n))
    if (n === STAGES.length - 1) completeRiskModule('tda')
    else startRiskModule('tda')
  }

  const pickAnalysis = (id: string) => {
    setChosenAnalysis(id)
    setChosenWindow(null)
    setEpsilon(null)
  }

  const started = (id: string) => {
    setFormOpen(false)
    pickAnalysis(id)
  }

  const headerScore = unlocked === STAGES.length - 1 && score?.score != null ? score.score : null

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
                options={windows.map((w) => ({ value: w.id, label: windowLabel(w) }))}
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
                        {!tw.skipped_reason && slider && <div className="mb-4">{slider}</div>}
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
                        {!tw.skipped_reason && slider && <div className="mb-4">{slider}</div>}
                        {tw.skipped_reason ? (
                          <Skipped reason={tw.skipped_reason} />
                        ) : diagram.error ? (
                          <Failure error={diagram.error} onRetry={diagram.retry} />
                        ) : !diagram.data ? (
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
                              <p className="mt-1 text-center text-xs text-[var(--color-text-muted)]">
                                Shaded: the features alive at ε, born at or before it and dying after it.
                              </p>
                            </div>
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
                        {!tw.skipped_reason && slider && <div className="mb-4">{slider}</div>}
                        {tw.skipped_reason ? (
                          <Skipped reason={tw.skipped_reason} />
                        ) : landscape.error ? (
                          <Failure error={landscape.error} onRetry={landscape.retry} />
                        ) : !landscape.data ? (
                          <Loading what="the landscape" />
                        ) : (
                          (() => {
                            const peak = Math.max(0, ...landscape.data.levels.flat())
                            const divisor = peak > 0 ? peak : 1
                            const { grid } = landscape.data
                            const lo = grid[0] ?? 0
                            const span = (grid.at(-1) ?? 1) - lo || 1
                            const at = scale === null ? null : landscapeAt(landscape.data, scale)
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
                                {at && (
                                  <p className="mono mt-1 text-sm text-[var(--color-text-secondary)]" data-testid="landscape-at-epsilon">
                                    At ε ≈ {at.point.toFixed(3)}:{' '}
                                    {at.values.map((v, k) => `λ${k + 1} ${norm(v)}`).join(' · ')}
                                  </p>
                                )}
                                {at && (
                                  <p className="text-xs text-[var(--color-text-muted)]">
                                    The stored levels at the grid point nearest ε, unscaled. λk(ε) is the k-th largest
                                    height of a loop's tent at ε: zero where no loop is alive.
                                  </p>
                                )}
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
                        <Panel title="Topology Signal">
                          {scoresRead.error ? (
                            <Failure error={scoresRead.error} onRetry={scoresRead.retry} />
                          ) : !scoresRead.data ? (
                            <Loading what="the score" />
                          ) : (
                            <div className="flex flex-col items-center gap-2 py-4">
                              <span className="text-xs font-medium uppercase tracking-wide text-[var(--color-text-muted)]">
                                Structural risk · window ending {tw.end}
                              </span>
                              {score?.score != null ? (
                                <>
                                  <span className="mono text-5xl font-bold text-[var(--color-text-primary)]" data-testid="score">
                                    {score.score.toFixed(1)}
                                    <span className="text-xl text-[var(--color-text-muted)]"> / 100</span>
                                  </span>
                                  <RiskBadge level={scoreToLevel(score.score)} size="lg" />
                                </>
                              ) : (
                                <span className="text-sm text-[var(--color-text-secondary)]" data-testid="score-reason">
                                  No score for this window: {score?.reason ?? tw.score_reason ?? 'none stored'}
                                </span>
                              )}
                              <span className="mt-1 text-sm text-[var(--color-text-secondary)]" data-testid="flag-sentence">
                                {windowFlagged
                                  ? 'This window is flagged as a regime transition'
                                  : 'This window is not flagged as a regime transition'}
                              </span>
                            </div>
                          )}
                          {transitionsRead.error ? (
                            <Failure error={transitionsRead.error} onRetry={transitionsRead.retry} />
                          ) : !transitionsRead.data ? (
                            <Loading what="the transitions" />
                          ) : latestFlag ? (
                            <>
                              <ShiftTimeline
                                shiftLabel={`Topology shift ${latestFlag.window_end}`}
                                shiftPositionPct={positionPct(analysis, latestFlag.window_end)}
                              />
                              <p className="text-xs text-[var(--color-text-muted)]">
                                The marker is the latest flagged window's end, placed between the analysis start ({analysis.start})
                                and end ({analysis.end}).
                              </p>
                            </>
                          ) : (
                            <p className="text-sm text-[var(--color-text-secondary)]" data-testid="no-transition">
                              No transition flagged
                            </p>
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
