// Registry describing the three risk lenses a user can run.
// Every risk view reads module metadata from here so that a run of one, two,
// or all three modules renders from the same shape.

import { scoreToLevel } from '../../components/status/RiskBadge'
import type { TdaResult } from '../../demo/demoState'
import type { RiskModuleDefinition, RiskModuleKey } from '../../types'
import { ML_PREDICTION, STRESS_RESULT, TDA_ANALYSIS } from './data'

export const RISK_MODULE_ORDER: RiskModuleKey[] = ['stress', 'tda', 'ml']

export const RISK_MODULES: Record<RiskModuleKey, RiskModuleDefinition> = {
  stress: {
    key: 'stress',
    title: 'Stress Testing',
    short: 'Stress',
    question: 'What if disaster strikes?',
    route: '/risk/stress-testing',
    weight: 31,
    score: STRESS_RESULT.score,
    level: STRESS_RESULT.level,
    completedAt: STRESS_RESULT.completedAt,
    driverLabel: 'Correlation Convergence (Stress)',
    metrics: [
      { label: 'Maximum Loss', value: `${STRESS_RESULT.maxLossPct}%`, tone: 'negative' },
      { label: 'Recovery Time', value: `${STRESS_RESULT.recoveryDays} days` },
    ],
    explanation: [
      'Under the correlated-failure scenario, portfolio losses increase because several large positions become exposed to the same market movement.',
    ],
  },
  tda: {
    key: 'tda',
    title: 'TDA Analysis',
    short: 'TDA',
    question: 'Is market structure changing?',
    route: '/risk/tda-analysis',
    weight: 38,
    score: TDA_ANALYSIS.score,
    level: TDA_ANALYSIS.level,
    completedAt: TDA_ANALYSIS.completedAt,
    driverLabel: 'Structural Change (TDA)',
    metrics: [
      { label: 'Shift Detected', value: TDA_ANALYSIS.shiftDetectedAt, tone: 'negative' },
      { label: 'Window', value: `${TDA_ANALYSIS.windowDays} days` },
    ],
    explanation: [
      'Market structure has become significantly more interconnected over the latest rolling windows.',
      'This reduces diversification and indicates a transition toward a more synchronized market state.',
    ],
  },
  ml: {
    key: 'ml',
    title: 'ML Prediction',
    short: 'ML',
    question: 'What does the data suggest?',
    route: '/ml/predictions',
    weight: 22,
    score: ML_PREDICTION.score,
    level: ML_PREDICTION.level,
    completedAt: ML_PREDICTION.completedAt,
    driverLabel: 'Drawdown Probability (ML)',
    metrics: [
      { label: 'Drawdown Probability', value: `${ML_PREDICTION.drawdownProbabilityPct}%`, tone: 'negative' },
      { label: 'Market Regime', value: ML_PREDICTION.marketRegime, tone: 'negative' },
    ],
    explanation: [
      'The predicted drawdown probability increased primarily because correlation changes and volatility have moved sharply higher.',
    ],
  },
}

export type RiskModuleSet = Record<RiskModuleKey, RiskModuleDefinition>

/** The TDA page has not published a result for the analysis it shows. */
export const TDA_NOT_REPORTED = 'Open the TDA analysis to compute its score.'

/**
 * The TDA lens built from the result the TDA page published (ADR 10 amendment, DL-055): the
 * regime-shift score of the latest window at the chosen ε, never the fixed mock score. A lens with
 * no score carries the reason, and the composite leaves it out.
 */
export function tdaModule(result: TdaResult | null): RiskModuleDefinition {
  const base = RISK_MODULES.tda
  if (!result) {
    return { ...base, score: 0, level: 'LOW', metrics: [], explanation: [TDA_NOT_REPORTED], unscoredReason: TDA_NOT_REPORTED }
  }
  const epsilon = `ε = ${result.scale.toFixed(3)}${result.exploratory ? ' (exploratory)' : ''}`
  const loops =
    result.loops === null ? '—' : result.loopsBefore === null ? String(result.loops) : `${result.loopsBefore} → ${result.loops}`
  const metrics: RiskModuleDefinition['metrics'] = [
    result.flaggedAt
      ? { label: 'Shift Detected', value: result.flaggedAt, tone: 'negative' }
      : { label: 'Shift Detected', value: 'None at this ε' },
    { label: 'Loops (H1) at ε', value: loops },
    { label: 'Scale', value: epsilon },
    { label: 'Window', value: `${result.windowLength} sessions to ${result.windowEnd}` },
    { label: 'Analysis', value: result.analysisLabel },
  ]
  const changed =
    result.loops === null || result.loopsBefore === null || result.distance === null
      ? `The window ending ${result.windowEnd} has no analysed window just before it to compare with.`
      : `From the window before to the one ending ${result.windowEnd}, the loops (H1) born by ${epsilon} went from ${result.loopsBefore} to ${result.loops}, and the persistence landscape moved ${String(Number(result.distance.toPrecision(3)))}` +
        (result.threshold === null
          ? ' (too few earlier windows for a flag threshold yet).'
          : ` against a flag threshold of ${String(Number(result.threshold.toPrecision(3)))}.`)
  const flagged = result.flaggedAt
    ? `${result.flaggedCount} ${result.flaggedCount === 1 ? 'window of the analysis is flagged as a regime shift' : 'windows of the analysis are flagged as regime shifts'} at this ε; the latest up to this one ends ${result.flaggedAt}.`
    : 'No window up to this one is flagged as a regime shift at this ε.'
  const source = `Analysis of ${result.analysisLabel}, read live from the risk service.`
  const exploratory = result.exploratory
    ? ['This ε is neither the analysis default nor 2, so the result is exploratory.']
    : []
  const common = { ...base, metrics, completedAt: result.completedAt }
  if (result.score === null) {
    const reason = result.reason ?? TDA_NOT_REPORTED
    return {
      ...common,
      score: 0,
      level: 'LOW',
      explanation: [`The window ending ${result.windowEnd} has no regime-shift score: ${reason}.`, changed, flagged, source, ...exploratory],
      summary: `Topology analysis has no regime-shift score for the window ending ${result.windowEnd}: ${reason}.`,
      unscoredReason: reason,
    }
  }
  const score = Math.round(result.score)
  return {
    ...common,
    score,
    level: scoreToLevel(score),
    explanation: [
      changed,
      `Against the trailing year of window-to-window moves that scores ${score} / 100 (50 is a typical move), the regime-shift score.`,
      flagged,
      source,
      ...exploratory,
    ],
    summary: result.flaggedAt
      ? `Topology analysis flags a regime shift in how the portfolio assets move together: the loops (H1) of the window ending ${result.flaggedAt} reorganised past the threshold.`
      : `Topology analysis scores the latest change in how the portfolio assets move together at ${score} / 100, with no regime shift flagged.`,
  }
}

/** The registry with the TDA lens replaced by the published result. */
export function liveRiskModules(tda: TdaResult | null): RiskModuleSet {
  return { ...RISK_MODULES, tda: tdaModule(tda) }
}

export function sortModuleKeys(keys: RiskModuleKey[]): RiskModuleKey[] {
  return RISK_MODULE_ORDER.filter((k) => keys.includes(k))
}

export function moduleNameList(keys: RiskModuleKey[]): string {
  const names = sortModuleKeys(keys).map((k) => RISK_MODULES[k].title)
  if (names.length <= 1) return names.join('')
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}
