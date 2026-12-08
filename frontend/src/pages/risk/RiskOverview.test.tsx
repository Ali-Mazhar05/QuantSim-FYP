import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it } from 'vitest'
import { type TdaResult, useDemoStore } from '../../demo/demoState'
import RiskOverview from './RiskOverview'

// ADR 10 amendment, DL-055: the TDA card shows the result the TDA page published.

const RESULT: TdaResult = {
  analysisId: '3a6f2b1e-9c4d-4e8a-b7f0-5d2c1e0a9b81',
  scale: 1.3,
  exploratory: true,
  windowEnd: '2025-04-30',
  score: 68.656,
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

function renderWithTda(result: TdaResult | null) {
  useDemoStore.getState().completeRiskModule('tda')
  useDemoStore.getState().publishTdaResult(result)
  render(
    <MemoryRouter>
      <RiskOverview />
    </MemoryRouter>,
  )
}

afterEach(() => useDemoStore.getState().resetDemo())

describe('Risk Overview TDA card', () => {
  it('shows the published regime-shift score, ε and shift date', () => {
    renderWithTda(RESULT)
    expect(screen.getByTestId('tda-score')).toHaveTextContent('69')
    expect(screen.getByText('ε = 1.300 (exploratory)')).toBeInTheDocument()
    expect(screen.getByText('2025-04-23')).toBeInTheDocument()
    expect(screen.getByText('60 sessions to 2025-04-30')).toBeInTheDocument()
    expect(screen.getByText('2 → 3')).toBeInTheDocument()
    expect(screen.getByText('8 names, 2025-01-02 to 2025-04-30')).toBeInTheDocument()
  })

  it('shows the reason, and no score, when the window has none', () => {
    renderWithTda({ ...RESULT, score: null, reason: 'insufficient history' })
    expect(screen.getByTestId('tda-unscored')).toHaveTextContent(
      'No score: insufficient history. It is left out of the composite.',
    )
    expect(screen.queryByTestId('tda-score')).not.toBeInTheDocument()
  })

  it('never shows the fixed mock score when nothing was published', () => {
    renderWithTda(null)
    expect(screen.getByTestId('tda-unscored')).toHaveTextContent('Open the TDA analysis to compute its score.')
    expect(screen.queryByText('84')).not.toBeInTheDocument()
  })
})
