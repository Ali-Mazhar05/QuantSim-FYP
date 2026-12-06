import { describe, expect, it } from 'vitest'
import { environments } from './fixtures/environments'
import { RECORDED_AAPL, correlation, replay, synthetic } from './fixtures/recorded'
import { setupMockServer } from './server'

// B-FR-19 (K4): the mock backend serves the recorded fixtures of contracts/fixtures (C3), not
// copies of them, wherever a recorded answer exists for an endpoint.
setupMockServer()

const BASE = 'http://localhost/api'

async function json(path: string, init?: RequestInit): Promise<{ status: number; body: any; headers: Headers }> {
  const response = await fetch(`${BASE}${path}`, init)
  return { status: response.status, body: await response.json(), headers: response.headers }
}

describe('MSW handlers built from contracts/fixtures', () => {
  it('serves the replay environment ticks of replay_ticks_2020.json, paged by after_seq, with its fingerprint', async () => {
    const first = await json(`/market/environments/${replay.environment.id}/ticks?after_seq=0&limit=500`)
    expect(first.status).toBe(200)
    expect(first.headers.get('X-Source-Fingerprint')).toBe(replay.environment.source_fingerprint)
    expect(first.body.items).toEqual(replay.items.slice(0, 500))
    expect(first.body.next_after_seq).toBe(500)
    const pages = [first.body.items]
    let after = first.body.next_after_seq as number | null
    while (after !== null) {
      const page = await json(`/market/environments/${replay.environment.id}/ticks?after_seq=${after}&limit=500`)
      pages.push(page.body.items)
      after = page.body.next_after_seq
    }
    expect(pages.flat()).toEqual(replay.items) // every recorded tick, once, in order
    expect(pages.flat()).toHaveLength(replay.environment.tick_count)
  })

  it('gives the replay environment of the list the recorded id, window and instrument ids', () => {
    const [env] = environments
    expect(env?.id).toBe(replay.environment.id)
    expect(env?.start_date).toBe(replay.environment.start_date)
    expect(env?.end_date).toBe(replay.environment.end_date)
    for (const id of env?.instrument_ids ?? []) {
      expect(replay.environment.instruments.map((i) => i.id)).toContain(id)
    }
  })

  it('serves daily candles of a recorded instrument from the same recorded bars, and folds them by interval', async () => {
    const daily = await json(`/market/instruments/${RECORDED_AAPL}/candles?interval=daily&from=2020-03-01&to=2020-03-31`)
    const march = replay.items.filter((t) => t.symbol === 'AAPL' && t.session_date?.startsWith('2020-03'))
    expect(daily.body.items.map((c: { close: string }) => c.close)).toEqual(march.map((t) => t.close))
    const monthly = await json(`/market/instruments/${RECORDED_AAPL}/candles?interval=monthly`)
    expect(monthly.body.items).toHaveLength(12)
    expect(monthly.body.items[2].sessions).toBe(march.length)
    expect(monthly.body.items[2].close).toBe(march.at(-1)?.close)
  })

  it('serves each path of synthetic_ticks.json for the recorded run', async () => {
    for (const path of synthetic.paths) {
      const page = await json(`/simulation/runs/${synthetic.run.id}/ticks?path=${path.path_index}`)
      expect(page.headers.get('X-Source-Fingerprint')).toBe(synthetic.run.source_fingerprint)
      expect(page.body.items).toEqual(path.items)
      expect(page.body.next_after_seq).toBeNull()
    }
    expect((await json(`/simulation/runs/${synthetic.run.id}/ticks?path=${synthetic.run.n_paths}`)).status).toBe(422)
  })

  it('answers POST /market/correlations with correlation_rolling_60_5.json', async () => {
    const answer = await json('/market/correlations', { method: 'POST', body: '{}', headers: { 'Content-Type': 'application/json' } })
    expect(answer.body).toEqual(correlation)
    expect(answer.body.windows.length).toBeGreaterThan(0)
    expect(answer.body).not.toHaveProperty('meta')
  })
})
