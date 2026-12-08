import type { TradingComponents } from '../../../services/generated'

type Schemas = TradingComponents['schemas']

// The trading service's answers for one quant's strategy and two portfolios, typed against the
// generated schema: P1 has run (a seven-event log on the demo fixture), P2 has not.

export const STRATEGY_ID = '11111111-1111-4111-8111-111111111111'
export const RAN_PORTFOLIO_ID = '22222222-2222-4222-8222-222222222222'
export const FRESH_PORTFOLIO_ID = '33333333-3333-4333-8333-333333333333'
export const DEMO_ENVIRONMENT_ID = '5d0c6c1e-7a14-4a14-8a14-000000000001'
const OWNER = '66666666-6666-4666-8666-666666666666'
const CREATED = '2026-11-01T00:00:00Z'

export const strategy: Schemas['StrategyOut'] = {
  id: STRATEGY_ID,
  name: 'Momentum 2',
  kind: 'momentum',
  params: { lookback: 2, top_n: 1, rebalance_every: 2, max_position: '0.9', cash_buffer: '0.02' },
  owner_id: OWNER,
  created_at: CREATED,
  updated_at: CREATED,
}

export const ranPortfolio: Schemas['PortfolioOut'] = {
  id: RAN_PORTFOLIO_ID,
  name: 'Replay portfolio',
  strategy_id: STRATEGY_ID,
  strategy_name: 'Momentum 2',
  strategy_kind: 'momentum',
  owner_id: OWNER,
  initial_capital: '10000.00',
  base_currency: 'USD',
  cost_model: { fixed: '1.00', per_share: '0', pct: '0' },
  slippage_model: { kind: 'fixed_bps', bps: '5' },
  env_type: 'replay',
  replay_environment_id: DEMO_ENVIRONMENT_ID,
  simulation_run_id: null,
  path_index: null,
  source_fingerprint: 'fixture',
  created_at: CREATED,
  updated_at: CREATED,
}

export const freshPortfolio: Schemas['PortfolioOut'] = {
  ...ranPortfolio,
  id: FRESH_PORTFOLIO_ID,
  name: 'Fresh portfolio',
  source_fingerprint: null,
}

export const demoEnvironment: Schemas['DemoEnvironmentOut'] = {
  id: DEMO_ENVIRONMENT_ID,
  name: 'A14 two-symbol fixture',
  env_type: 'replay',
  sessions: 10,
  start_date: '2026-01-05',
  end_date: '2026-01-16',
}

function event(seq: number, type: string, payload: Record<string, unknown>): Schemas['EventOut'] {
  return {
    seq,
    type,
    version: 1,
    event_time: `2026-01-0${5 + Math.floor(seq / 3)}T21:00:00Z`,
    payload,
    prev_hash: seq === 1 ? null : `h${seq - 1}`,
    hash: `h${seq}`,
  }
}

export const tradeLog: Schemas['EventOut'][] = [
  event(1, 'RUN_STARTED', { strategy_kind: 'momentum' }),
  event(2, 'TICK', { session: 0, ts: '2026-01-05T21:00:00Z' }),
  event(3, 'ORDER_PLACED', { order_id: 'o1', session: 0, symbol: 'AAA', side: 'buy', quantity: 90, order_type: 'market' }),
  event(4, 'TICK', { session: 1, ts: '2026-01-06T21:00:00Z' }),
  event(5, 'ORDER_FILLED', {
    order_id: 'o1',
    session: 1,
    symbol: 'AAA',
    side: 'buy',
    quantity: 90,
    reference_price: '100.00',
    fill_price: '100.05',
    slippage: '0.05',
    cost_total: '1.00',
  }),
  event(6, 'VALUED', { session: 1, portfolio_value: '10044.50' }),
  event(7, 'RUN_COMPLETED', { sessions: 2, final_value: '10044.50' }),
]

export const valueSeries: Schemas['ValuePointOut'][] = [
  {
    session: 1,
    ts: '2026-01-06T21:00:00Z',
    seq: 6,
    cash: '994.50',
    market_value: '9050.00',
    value: '10044.50',
    realised_pnl: '0',
    unrealised_pnl: '44.50',
    total_costs: '1.00',
  },
]

export const metrics: Schemas['MetricsOut'] = {
  portfolio_id: RAN_PORTFOLIO_ID,
  final_seq: 7,
  final_hash: 'h7',
  sessions: 2,
  initial_capital: '10000.00',
  final_value: '10044.50',
  trades: 1,
  total_costs: '1.00',
  total_return: null,
  volatility: null,
  sharpe: null,
  max_drawdown: null,
  turnover: null,
  pending: [],
}
