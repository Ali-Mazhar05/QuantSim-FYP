import type { MarketComponents } from '../../../services/generated'
import { RECORDED_AAPL, RECORDED_MSFT, replay } from './recorded'

// Typed against the generated schema, so a renamed or removed field fails the type check here
// too. No recorded answer of GET /environments exists in contracts/fixtures, so the list is
// hand-written; the replay environment carries the recorded fixture's id, window and instrument
// ids, so its ticks and candles come from replay_ticks_2020.json.
export const environments: MarketComponents['schemas']['EnvironmentOut'][] = [
  {
    id: replay.environment.id,
    name: 'Big tech 2020 replay',
    type: 'historical_replay',
    universe: 'Big tech',
    instrument_ids: [RECORDED_AAPL, RECORDED_MSFT],
    symbols: ['AAPL', 'MSFT'],
    start_date: replay.environment.start_date,
    end_date: replay.environment.end_date,
    frequency: 'daily',
    status: 'ready',
    created_by: '9d1e5c7b-2222-4b00-8000-000000000001',
    created_at: '2026-11-10T09:00:00Z',
  },
  {
    id: '6f1c2a4e-3b8d-4f7a-9c21-0a5e7d9b1c02',
    name: 'Synthetic draft',
    type: 'synthetic',
    universe: 'Big tech',
    instrument_ids: [RECORDED_AAPL],
    symbols: ['AAPL'],
    start_date: '2025-01-02',
    end_date: '2025-12-31',
    frequency: 'daily',
    status: 'draft',
    created_by: '9d1e5c7b-2222-4b00-8000-000000000001',
    created_at: '2026-11-12T09:00:00Z',
  },
]
