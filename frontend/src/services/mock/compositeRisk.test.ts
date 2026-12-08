import { describe, expect, it } from 'vitest'
import type { TdaResult } from '../../demo/demoState'
import { buildRiskAlerts } from './alerts'
import { buildCompositeRisk } from './compositeRisk'
import { RISK_MODULES, TDA_NOT_REPORTED, liveRiskModules, tdaModule } from './riskModules'

// ADR 10 amendment, DL-055: the TDA lens on the risk pages is the result the TDA page published,
// the regime-shift score at the chosen ε, never the fixed mock score.

const RESULT: TdaResult = {
  analysisId: '3a6f2b1e-9c4d-4e8a-b7f0-5d2c1e0a9b81',
  scale: 1.250082,
  exploratory: false,
  windowEnd: '2025-04-30',
  score: 68.702,
  reason: null,
  flaggedAt: '2025-04-23',
  flaggedCount: 1,
  windowLength: 60,
  analysisLabel: '8 names, 2025-01-02 to 2025-04-30',
  completedAt: '2026-12-04T10:00:03Z',
  loops: 3,
  loopsBefore: 2,
  distance: 0.002943,
  threshold: 0.005334,
}

const value = (label: string, result: TdaResult | null) =>
  tdaModule(result).metrics.find((m) => m.label === label)?.value

describe('the live TDA lens', () => {
  it('takes its score, level and metrics from the published result', () => {
    const mod = tdaModule(RESULT)
    expect(mod.score).toBe(69)
    expect(mod.level).toBe('ELEVATED')
    expect(mod.unscoredReason).toBeUndefined()
    expect(value('Shift Detected', RESULT)).toBe('2025-04-23')
    expect(value('Window', RESULT)).toBe('60 sessions to 2025-04-30')
    expect(value('Scale', RESULT)).toBe('ε = 1.250')
    expect(value('Loops (H1) at ε', RESULT)).toBe('2 → 3')
    expect(value('Analysis', RESULT)).toBe('8 names, 2025-01-02 to 2025-04-30')
    expect(mod.completedAt).toBe('2026-12-04T10:00:03Z')
  })

  it('explains the score in two sentences, by the loops (H1)', () => {
    const mod = tdaModule(RESULT)
    expect(mod.explanation).toEqual([
      'The loops (H1) between the assets reorganised past the threshold in the window ending 2025-04-23: a regime shift.',
      'Regime-shift score for the window ending 2025-04-30, at ε = 1.250.',
    ])
    expect(mod.summary).toBe('Topology analysis flags a regime shift in the window ending 2025-04-23.')
  })

  it('labels an exploratory ε and says when no shift is flagged', () => {
    const result = { ...RESULT, scale: 1.3, exploratory: true, flaggedAt: null, flaggedCount: 0 }
    expect(value('Scale', result)).toBe('ε = 1.300 (exploratory)')
    expect(value('Shift Detected', result)).toBe('None at this ε')
    expect(tdaModule(result).explanation).toEqual([
      'The loops (H1) between the assets changed within their usual range: no regime shift is flagged.',
      'Regime-shift score for the window ending 2025-04-30, at ε = 1.300, exploratory.',
    ])
  })

  it('has no score, and says why, when the window has none or nothing was published', () => {
    const unscored = tdaModule({ ...RESULT, score: null, reason: 'no variation in the trailing windows' })
    expect(unscored.unscoredReason).toBe('no variation in the trailing windows')
    expect(tdaModule(null).unscoredReason).toBe(TDA_NOT_REPORTED)
    expect(tdaModule(null).score).not.toBe(RISK_MODULES.tda.score)
  })
})

describe('the composite with the live TDA lens', () => {
  it('weights the published score like any other lens', () => {
    const composite = buildCompositeRisk(['stress', 'tda'], liveRiskModules(RESULT))
    const tda = composite?.breakdown.find((row) => row.key === 'tda')
    expect(tda?.score).toBe(69)
    const stress = RISK_MODULES.stress
    expect(composite?.compositeScore).toBe(Math.round((stress.weight * stress.score + 38 * 69) / (stress.weight + 38)))
    expect(composite?.unscored).toEqual([])
  })

  it('leaves an unscored TDA lens out, and says so', () => {
    const modules = liveRiskModules({ ...RESULT, score: null, reason: 'insufficient history' })
    const composite = buildCompositeRisk(['stress', 'tda'], modules)
    expect(composite?.modules).toEqual(['stress'])
    expect(composite?.compositeScore).toBe(RISK_MODULES.stress.score)
    expect(composite?.unscored).toEqual([{ key: 'tda', title: 'TDA Analysis', reason: 'insufficient history' }])
    expect(composite?.coverageNote).toContain('TDA Analysis ran without a score.')
    expect(composite?.interpretation.at(-1)).toBe(
      'TDA Analysis ran but has no score, so it is left out: insufficient history',
    )
  })

  it('is null when the only lens run has no score', () => {
    expect(buildCompositeRisk(['tda'], liveRiskModules(null))).toBeNull()
  })

  it('says what the topology analysis found: a flagged shift, or a score with none', () => {
    const flagged = buildCompositeRisk(['stress', 'tda'], liveRiskModules(RESULT))
    expect(flagged?.interpretation).toContain(
      'Topology analysis flags a regime shift in the window ending 2025-04-23.',
    )
    const quiet = buildCompositeRisk(['stress', 'tda'], liveRiskModules({ ...RESULT, score: 12, flaggedAt: null, flaggedCount: 0 }))
    expect(quiet?.interpretation).toContain(
      'Topology analysis flags no regime shift (score 12 / 100).',
    )
  })
})

describe('the TDA alert', () => {
  it('fires on the published score, and not below the alert line', () => {
    const high = liveRiskModules({ ...RESULT, score: 91 })
    const alerts = buildRiskAlerts(buildCompositeRisk(['tda'], high), high)
    expect(alerts.map((a) => a.detail)).toEqual([
      'Regime-shift score 91 / 100 crossed the alert line of 50. Topology analysis flags a regime shift in the window ending 2025-04-23.',
    ])
    expect(alerts[0].createdAt).toBe('2026-12-04T10:00:03Z')

    const low = liveRiskModules({ ...RESULT, score: 20 })
    expect(buildRiskAlerts(buildCompositeRisk(['tda'], low), low)).toEqual([])
  })
})
