import type { MarketComponents, SimulationComponents } from '../../../services/generated'
import correlationText from '../../../../../contracts/fixtures/correlation_rolling_60_5.json?raw'
import replayText from '../../../../../contracts/fixtures/replay_ticks_2020.json?raw'
import syntheticText from '../../../../../contracts/fixtures/synthetic_ticks.json?raw'

// The recorded fixtures of contracts/fixtures (C3), read as they are committed: made by
// scripts/make-fixtures.py, never edited by hand. The handlers serve these files where one exists
// for an endpoint, so a page under test sees the same data the contract tests of Lanes A and C see.
// Imported as text (`?raw`, typed by vite/client) and parsed here, so no JSON module setting is needed.

type Market = MarketComponents['schemas']
type Simulation = SimulationComponents['schemas']

const load = <T,>(text: string): T => JSON.parse(text) as T

/** replay_ticks_2020.json: five names, every 2020 session, as GET /environments/{id}/ticks pages them. */
export interface ReplayFixture {
  environment: {
    id: string
    name: string
    type: 'historical_replay'
    frequency: 'daily'
    start_date: string
    end_date: string
    instruments: { id: string; symbol: string }[]
    source_fingerprint: string
    tick_count: number
  }
  items: Market['Tick'][]
  next_after_seq: number | null
}

/** synthetic_ticks.json: three paths of one seeded run, as GET /runs/{id}/ticks?path= pages them. */
export interface SyntheticFixture {
  run: {
    id: string
    model: 'gbm' | 'ou' | 'merton'
    seed: number
    n_paths: number
    n_steps: number
    symbols: string[]
    source_fingerprint: string
    median_path_index: number
  }
  paths: { path_index: number; items: Simulation['Tick'][]; next_after_seq: number | null }[]
}

export const replay = load<ReplayFixture>(replayText)
export const synthetic = load<SyntheticFixture>(syntheticText)
/** correlation_rolling_60_5.json without its `meta`: the answer of POST /api/market/correlations. */
export const correlation: Market['CorrelationResponse'] = (() => {
  const { meta: _meta, ...response } = load<Market['CorrelationResponse'] & { meta: unknown }>(correlationText)
  return response
})()

/** The recorded instrument id of a symbol (AAPL, MSFT, NVDA, TSLA, KO). */
export function instrumentOf(symbol: string): string {
  const found = replay.environment.instruments.find((i) => i.symbol === symbol)
  if (!found) throw new Error(`${symbol} is not in the recorded replay fixture`)
  return found.id
}

export const RECORDED_AAPL = instrumentOf('AAPL')
export const RECORDED_MSFT = instrumentOf('MSFT')

/** Every recorded daily bar of one instrument as a candle, oldest first; null for an unknown id. */
export function recordedDailyCandles(instrumentId: string): Market['CandleOut'][] | null {
  const ticks = replay.items.filter((t) => t.instrument_id === instrumentId)
  if (ticks.length === 0) return null
  return ticks.map((t) => {
    const day = t.session_date ?? t.ts.slice(0, 10)
    return {
      session_date: day,
      period_start: day,
      open: t.open,
      high: t.high,
      low: t.low,
      close: t.close,
      adj_close: t.close, // the fixture's prices are already adjusted
      volume: t.volume,
      sessions: 1,
    }
  })
}

/** The trading dates of the recorded window (2020), and the date of session `index`. */
export const replayDays: string[] = (recordedDailyCandles(RECORDED_AAPL) ?? []).map((c) => c.session_date)
export const dayOf = (index: number): string => {
  const day = replayDays[index]
  if (day === undefined) throw new Error(`the recorded window has no session ${index}`)
  return day
}
