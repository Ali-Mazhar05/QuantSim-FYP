// Ensemble backtest (A20): the portfolio's strategy run over the first K paths of its
// simulation run, shown as the distribution of terminal returns with P(loss), VaR and CVaR.
// Only a portfolio bound to a simulation run has paths to run over.

import { BarChart3 } from 'lucide-react'
import { useEffect, useState } from 'react'
import Button from '../../components/forms/Button'
import Panel from '../../components/layout/Panel'
import StatusPill from '../../components/status/StatusPill'
import { useCan } from '../../demo/useCan'
import {
  type Ensemble,
  type Portfolio,
  MAX_ENSEMBLE_PATHS,
  RUN_POLL_MS,
  formatFraction,
  getEnsemble,
  listEnsembles,
  startEnsemble,
} from './tradingApi'
import { type Failure, failureOf } from './tradingFormat'
import { FailureState } from './tradingShared'

const DEFAULT_PATHS = 20

const TONE = { queued: 'neutral', running: 'info', succeeded: 'success', failed: 'danger' } as const

function Stat({ label, value, testId }: { label: string; value: string; testId: string }) {
  return (
    <div>
      <div className="text-[11px] uppercase tracking-wide text-[var(--color-text-muted)]">{label}</div>
      <div className="mono text-lg font-semibold text-[var(--color-text-primary)]" data-testid={testId}>
        {value}
      </div>
    </div>
  )
}

export default function EnsemblePanel({ portfolio }: { portfolio: Portfolio }) {
  const canRun = useCan('create_portfolios')
  const [paths, setPaths] = useState(DEFAULT_PATHS)
  const [ensembleId, setEnsembleId] = useState<string | null>(null)
  const [ensemble, setEnsemble] = useState<Ensemble | null>(null)
  const [failure, setFailure] = useState<Failure | null>(null)
  const [starting, setStarting] = useState(false)

  // The newest ensemble of this portfolio, if one was made before
  useEffect(() => {
    let cancelled = false
    listEnsembles(portfolio.id)
      .then((rows) => !cancelled && rows.length > 0 && setEnsembleId((current) => current ?? rows[0].id))
      .catch(() => undefined)
    return () => {
      cancelled = true
    }
  }, [portfolio.id])

  // Follows the chosen ensemble until its job has finished
  useEffect(() => {
    if (!ensembleId) return
    let cancelled = false
    let timer: number | undefined
    const poll = () => {
      getEnsemble(portfolio.id, ensembleId)
        .then((found) => {
          if (cancelled) return
          setEnsemble(found)
          if (found.status === 'queued' || found.status === 'running') timer = window.setTimeout(poll, RUN_POLL_MS)
        })
        .catch((error: unknown) => !cancelled && setFailure(failureOf(error)))
    }
    poll()
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [portfolio.id, ensembleId])

  const start = () => {
    setStarting(true)
    setFailure(null)
    startEnsemble(portfolio.id, paths)
      .then((accepted) => {
        setEnsemble(null)
        setEnsembleId(accepted.ensemble_id)
      })
      .catch((error: unknown) => setFailure(failureOf(error)))
      .finally(() => setStarting(false))
  }

  const valid = Number.isInteger(paths) && paths >= 1 && paths <= MAX_ENSEMBLE_PATHS
  const highest = Math.max(1, ...(ensemble?.histogram ?? []).map((b) => b.count))
  const done = ensemble?.status === 'succeeded'

  return (
    <Panel
      title="Ensemble Backtest"
      subtitle={`${portfolio.strategy_name} over the first paths of its simulation run`}
    >
      <div className="flex flex-col gap-4" data-testid="ensemble-panel">
        <div className="flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-xs text-[var(--color-text-muted)]">
            Paths
            <input
              type="number"
              min={1}
              max={MAX_ENSEMBLE_PATHS}
              value={paths}
              onChange={(e) => setPaths(Number(e.target.value))}
              className="w-24 rounded border border-[var(--color-border-strong)] bg-[var(--color-bg-2)] px-2 py-1 text-sm text-[var(--color-text-primary)]"
              data-testid="ensemble-paths"
            />
          </label>
          <Button
            icon={BarChart3}
            size="sm"
            onClick={start}
            disabled={!canRun || !valid || starting}
            title={canRun ? undefined : 'Your role cannot do this'}
            data-testid="ensemble-run"
          >
            Run Ensemble
          </Button>
          {ensemble && (
            <span data-testid="ensemble-status" data-status={ensemble.status}>
              <StatusPill tone={TONE[ensemble.status]} dot>
                {ensemble.status === 'running'
                  ? `Running ${Math.round(ensemble.progress * ensemble.paths)} / ${ensemble.paths} paths`
                  : `${ensemble.status[0].toUpperCase()}${ensemble.status.slice(1)} · ${ensemble.paths} paths`}
              </StatusPill>
            </span>
          )}
        </div>

        {failure && <FailureState failure={failure} />}
        {ensemble?.status === 'failed' && ensemble.error && (
          <div role="alert" className="text-xs text-[var(--color-risk-severe)]">
            {ensemble.error}
          </div>
        )}

        {done && ensemble && (
          <>
            <div className="grid grid-cols-2 gap-4 md:grid-cols-5">
              <Stat label="P(loss)" value={formatFraction(ensemble.p_loss)} testId="ensemble-p-loss" />
              <Stat label="Mean return" value={formatFraction(ensemble.mean_return)} testId="ensemble-mean" />
              <Stat label="Median return" value={formatFraction(ensemble.median_return)} testId="ensemble-median" />
              <Stat label="VaR 95%" value={formatFraction(ensemble.var_95)} testId="ensemble-var" />
              <Stat label="CVaR 95%" value={formatFraction(ensemble.cvar_95)} testId="ensemble-cvar" />
            </div>
            {ensemble.var_95 === null && (
              <div className="text-xs text-[var(--color-text-muted)]">VaR and CVaR need at least 20 paths.</div>
            )}
            <div>
              <div className="mb-2 text-xs text-[var(--color-text-muted)]">Terminal return distribution</div>
              <div className="flex h-32 items-end gap-1" data-testid="ensemble-histogram">
                {ensemble.histogram.map((bin) => (
                  <div
                    key={bin.lower}
                    title={`${formatFraction(bin.lower)} to ${formatFraction(bin.upper)}: ${bin.count}`}
                    className={
                      Number(bin.upper) <= 0
                        ? 'flex-1 rounded-t bg-[var(--color-risk-severe)]/70'
                        : 'flex-1 rounded-t bg-[var(--color-accent)]/70'
                    }
                    style={{ height: `${(bin.count / highest) * 100}%` }}
                  />
                ))}
              </div>
              <div className="mt-1 flex justify-between text-[11px] text-[var(--color-text-muted)]">
                <span>{formatFraction(ensemble.min_return)}</span>
                <span>{formatFraction(ensemble.max_return)}</span>
              </div>
            </div>
            <div className="mono break-all text-[11px] text-[var(--color-text-muted)]" data-testid="ensemble-hash">
              {ensemble.distribution_hash}
            </div>
          </>
        )}
      </div>
    </Panel>
  )
}
