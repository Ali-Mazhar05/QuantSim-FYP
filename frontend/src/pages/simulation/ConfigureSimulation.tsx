import { useQueryClient } from '@tanstack/react-query'
import clsx from 'clsx'
import { ArrowRight } from 'lucide-react'
import { useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import Button from '../../components/forms/Button'
import Panel from '../../components/layout/Panel'
import PageHeader from '../../components/layout/PageHeader'
import ErrorNote from '../../components/status/ErrorNote'
import ExtendedScopeBadge from '../../components/status/ExtendedScopeBadge'
import StatusPill from '../../components/status/StatusPill'
import { useCan } from '../../demo/useCan'
import { classifyError } from '../../hooks/apiError'
import { simulationKeys } from '../../hooks/keys/simulation'
import { useEnvironments } from '../../hooks/useEnvironments'
import { useCalibrations, useCreateRun, useRunLimits } from '../../hooks/useSimulation'
import { ApiError } from '../../services/api/client'
import { CalibrationRefusedError, type ModelName, ensureCalibrations } from '../../services/api/simulation'
import RunSizeFields from './RunSizeFields'
import { DEFAULT_PATHS, DEFAULT_STEPS, checkRunSize } from './runSize'

// Regime switching has no generator or fit in this iteration: shown as Extended, not selectable.
const MODELS: { id: ModelName | null; name: string; description: string; extended?: boolean }[] = [
  { id: 'gbm', name: 'GBM', description: 'Geometric Brownian Motion' },
  { id: 'merton', name: 'Jump Diffusion', description: 'Diffusion with discrete jump events' },
  { id: 'ou', name: 'Ornstein-Uhlenbeck', description: 'Mean-reverting stochastic process' },
  { id: null, name: 'Regime Switching', description: 'Markov-modulated volatility regimes', extended: true },
]

type Phase = 'idle' | 'fitting' | 'starting'

export default function ConfigureSimulation() {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const canLaunch = useCan('launch_simulations')
  const { active, environments, error: environmentError } = useEnvironments()
  const { calibrations, error: calibrationError } = useCalibrations()
  const createRun = useCreateRun()
  const [model, setModel] = useState<ModelName>('gbm')
  const [phase, setPhase] = useState<Phase>('idle')
  const [problem, setProblem] = useState<string | null>(null)
  const [size, setSize] = useState({ paths: String(DEFAULT_PATHS), steps: String(DEFAULT_STEPS), seed: '' })
  const { limits } = useRunLimits()
  // one key per request: a double click starts one run, and a changed setting is a new request
  // (the service refuses a key that was already used for something else)
  const runKey = useRef({ request: '', key: '' })

  const chosen = MODELS.find((m) => m.id === model)
  const symbols = active?.instruments ?? []
  const check = checkRunSize(size, symbols.length, limits)
  // the instrument the calibration summary shows: the picked one, else the environment's first
  const [picked, setPicked] = useState<string | undefined>(undefined)
  const shownId = picked && active?.instrumentIds.includes(picked) ? picked : active?.instrumentIds[0]
  const fitted = active
    ? calibrations?.find(
        (c) =>
          c.calibration?.model === model &&
          c.calibration.instrument_id === shownId &&
          c.calibration.window_start === active.start &&
          c.calibration.window_end === active.end,
      )
    : undefined
  const busy = phase !== 'idle'
  // what the page needs before it can offer a run: the environments and the stored fits
  const loading = (environments === null && !environmentError) || (calibrations === null && !calibrationError)

  /** A calibration the service refused with a 422 problem (too little history, a model's own
   *  reason): at submit, or when the job's outcome is read. Named for its instrument when known. */
  function refusalOf(error: unknown): string | null {
    if (!(error instanceof ApiError) || error.status !== 422) return null
    const { code, reason, instrument_id: instrumentId } = error.body
    if (typeof code !== 'string' || typeof reason !== 'string') return null
    const index = typeof instrumentId === 'string' ? (active?.instrumentIds.indexOf(instrumentId) ?? -1) : -1
    const symbol = index >= 0 ? active?.instruments[index] : undefined
    return `The ${chosen?.name} model was refused${symbol ? ` for ${symbol}` : ''}: ${reason}`
  }

  async function start() {
    if (!active || !check.valid || check.paths === null || check.steps === null) return
    const { paths, steps, seed } = check
    setProblem(null)
    setPhase('fitting')
    try {
      const instruments = active.instrumentIds.map((id, i) => ({ id, symbol: active.instruments[i] ?? id }))
      const existing = calibrations ?? []
      const ids = await ensureCalibrations({
        model,
        instruments,
        start: active.start,
        end: active.end,
        existing,
      })
      await queryClient.invalidateQueries({ queryKey: simulationKeys.calibrations() })
      setPhase('starting')
      const body = {
        model,
        instruments: instruments.map((inst, i) => ({ instrument_id: inst.id, calibration_id: ids[i] })),
        n_paths: paths,
        n_steps: steps,
        ...(typeof seed === 'number' ? { seed } : {}),
      }
      const request = JSON.stringify(body)
      if (runKey.current.request !== request) runKey.current = { request, key: crypto.randomUUID() }
      const run = await createRun.mutateAsync({ body, key: runKey.current.key })
      navigate(`/simulation/run/${run.id}`)
    } catch (error) {
      setProblem(
        error instanceof CalibrationRefusedError
          ? `The ${chosen?.name} model was refused for ${error.symbol}: ${error.reason}`
          : (refusalOf(error) ?? classifyError(error).message),
      )
      setPhase('idle')
    }
  }

  return (
    <div className="qs-fade-in flex flex-col gap-6" data-testid="page-configure">
      <PageHeader
        eyebrow="Step 2 of 8 — Simulation"
        title="Simulation Configuration"
        description="Select a stochastic model and calibration source, then generate the Monte Carlo ensemble."
        breadcrumbs={[{ label: 'Simulations', to: '/simulation/runs' }, { label: 'Configure' }]}
      />

      {loading && (
        <p role="status" data-testid="configure-loading" className="text-sm text-[var(--color-text-muted)]">
          Loading environments and calibrations…
        </p>
      )}
      {environmentError && <ErrorNote error={environmentError} />}
      {calibrationError && <ErrorNote error={calibrationError} />}
      {environments !== null && !active && (
        <p role="status" className="text-sm text-[var(--color-text-secondary)]">
          There is no market environment to simulate yet. Create one first.
        </p>
      )}

      <Panel title="Model">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {MODELS.map((m) => {
            const selectable = m.id !== null
            const selected = m.id === model
            return (
              <button
                key={m.name}
                type="button"
                disabled={!selectable || busy}
                aria-pressed={selected}
                data-testid={`model-${m.id ?? 'extended'}`}
                onClick={() => m.id && setModel(m.id)}
                className={clsx(
                  'rounded border p-4 text-left transition-colors disabled:cursor-not-allowed disabled:opacity-60',
                  selected
                    ? 'border-[var(--color-accent-strong)] bg-[var(--color-accent)]/8'
                    : 'border-[var(--color-border-strong)] hover:border-[var(--color-border-strong)]/80',
                )}
              >
                <div className="flex items-center gap-1.5">
                  <span className={clsx('text-sm font-semibold', selected ? 'text-[var(--color-accent-strong)]' : 'text-[var(--color-text-primary)]')}>
                    {m.name}
                  </span>
                  {m.extended && <ExtendedScopeBadge compact />}
                </div>
                <div className="mt-1 text-xs text-[var(--color-text-muted)]">
                  {m.description}
                  {m.extended ? ' — not available yet' : ''}
                </div>
              </button>
            )
          })}
        </div>
      </Panel>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Panel title="Run Parameters">
          <dl className="grid grid-cols-2 gap-4 text-sm">
            <Item label="Environment" value={active?.name ?? '—'} />
            <Item label="Instruments" value={symbols.join(', ') || '—'} mono />
            <Item label="Confidence" value="95%" mono />
          </dl>
          <div className="mt-4">
            <RunSizeFields value={size} check={check} instruments={symbols.length} disabled={busy || !canLaunch} onChange={setSize} />
          </div>
        </Panel>

        <Panel
          title="Calibration Summary"
          subtitle={active ? `${chosen?.name} on ${active.start} to ${active.end}` : undefined}
          action={
            <div className="flex items-center gap-2">
              {active && active.instrumentIds.length > 1 && (
                <select
                  aria-label="Instrument"
                  data-testid="calibration-instrument"
                  className="rounded border border-[var(--color-border)] bg-[var(--color-surface)] px-2 py-1 text-xs"
                  value={shownId}
                  onChange={(e) => setPicked(e.target.value)}
                >
                  {active.instrumentIds.map((id, i) => (
                    <option key={id} value={id}>
                      {active.instruments[i] ?? id}
                    </option>
                  ))}
                </select>
              )}
              <StatusPill tone={fitted ? 'success' : 'neutral'}>{fitted ? 'Fitted' : 'Fitted when the run starts'}</StatusPill>
            </div>
          }
        >
          {fitted?.calibration ? (
            <dl className="grid grid-cols-2 gap-4 text-sm">
              {Object.entries(fitted.calibration.params).map(([name, value]) => (
                <Item key={name} label={name} value={Number(value).toPrecision(4)} mono />
              ))}
              <Item label="Returns" value={String(fitted.calibration.n_obs)} mono />
              <Item label="Converged" value={fitted.calibration.converged ? 'Yes' : 'No'} />
            </dl>
          ) : (
            <p className="text-sm text-[var(--color-text-secondary)]">
              The model is fitted to the environment&apos;s prices for each instrument when you run the simulation.
            </p>
          )}
        </Panel>
      </div>

      {problem && (
        <p role="alert" data-testid="configure-problem" className="text-sm text-[var(--color-risk-severe)]">
          {problem}
        </p>
      )}
      {phase !== 'idle' && (
        <p role="status" data-testid="configure-phase" className="text-sm text-[var(--color-text-secondary)]">
          {phase === 'fitting' ? `Fitting the ${chosen?.name} model to ${symbols.length} instrument${symbols.length === 1 ? '' : 's'}…` : 'Starting the simulation…'}
        </p>
      )}
      {!canLaunch && (
        <p className="text-sm text-[var(--color-text-muted)]">Your role can read simulations but not start one.</p>
      )}

      <div className="flex justify-end">
        <Button icon={ArrowRight} disabled={!canLaunch || !active || busy || !check.valid} onClick={() => void start()}>
          Run Simulation
        </Button>
      </div>
    </div>
  )
}

function Item({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <dt className="text-xs text-[var(--color-text-muted)]">{label}</dt>
      <dd className={clsx('mt-0.5 text-[var(--color-text-primary)]', mono && 'mono')}>{value}</dd>
    </div>
  )
}
