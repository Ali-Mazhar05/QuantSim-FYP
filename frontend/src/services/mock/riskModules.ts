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
  const at = `ε = ${result.scale.toFixed(3)}${result.exploratory ? ', exploratory' : ''}`
  const common = { ...base, metrics, completedAt: result.completedAt }
  if (result.score === null) {
    const reason = result.reason ?? TDA_NOT_REPORTED
    return {
      ...common,
      score: 0,
      level: 'LOW',
      explanation: [`No regime-shift score for the window ending ${result.windowEnd}: ${reason}.`],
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
      result.flaggedAt
        ? `The loops (H1) between the assets reorganised past the threshold in the window ending ${result.flaggedAt}: a regime shift.`
        : 'The loops (H1) between the assets changed within their usual range: no regime shift is flagged.',
      `Regime-shift score for the window ending ${result.windowEnd}, at ${at}.`,
    ],
    summary: result.flaggedAt
      ? `Topology analysis flags a regime shift in the window ending ${result.flaggedAt}.`
      : `Topology analysis flags no regime shift (score ${score} / 100).`,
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
