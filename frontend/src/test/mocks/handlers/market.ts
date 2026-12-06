import { http, HttpResponse } from 'msw'
import type { MarketComponents } from '../../../services/generated'
import { candles } from '../fixtures/candles'
import { environments } from '../fixtures/environments'
import { correlation, recordedDailyCandles, replay } from '../fixtures/recorded'
import { MARKET, problem } from './common'

type Candle = MarketComponents['schemas']['CandleOut']
type Interval = MarketComponents['schemas']['CandleSeries']['interval']

/** Monday of the ISO week of a date (YYYY-MM-DD). */
function weekOf(day: string): string {
  const date = new Date(`${day}T00:00:00Z`)
  date.setUTCDate(date.getUTCDate() - ((date.getUTCDay() + 6) % 7))
  return date.toISOString().slice(0, 10)
}

const BUCKET: Record<Interval, (day: string) => string> = {
  daily: (day) => day,
  weekly: weekOf,
  monthly: (day) => day.slice(0, 7),
  yearly: (day) => day.slice(0, 4),
}

/** Daily candles folded into an interval the way the market service does: first open, last close. */
function fold(daily: Candle[], interval: Interval): Candle[] {
  const result: Candle[] = []
  let key: string | null = null
  for (const c of daily) {
    const k = BUCKET[interval](c.session_date)
    const last = result.at(-1)
    if (last && k === key) {
      last.high = Number(c.high) > Number(last.high) ? c.high : last.high
      last.low = Number(c.low) < Number(last.low) ? c.low : last.low
      last.close = c.close
      last.adj_close = c.adj_close
      last.session_date = c.session_date
      last.volume = (Number(last.volume) + Number(c.volume)).toFixed(8)
      last.sessions += 1
    } else {
      result.push({ ...c })
      key = k
    }
  }
  return result
}

/** A page of a recorded tick feed after `after_seq`, as the services page it. */
export function tickPage<T extends { seq: number }>(items: T[], url: URL): { items: T[]; next_after_seq: number | null } {
  const after = Number(url.searchParams.get('after_seq') ?? 0)
  const limit = Number(url.searchParams.get('limit') ?? 1000)
  const rest = items.filter((t) => t.seq > after)
  const page = rest.slice(0, limit)
  return { items: page, next_after_seq: rest.length > page.length ? (page.at(-1)?.seq ?? null) : null }
}

/**
 * The market service's default answers. Recorded fixtures (contracts/fixtures) are served where one
 * exists: environment ticks (replay_ticks_2020.json), daily candles of the recorded instruments
 * (the same bars) and rolling correlations (correlation_rolling_60_5.json). The environment list and
 * candles of any other instrument have no recorded answer and stay hand-written. Tests override per case.
 */
export const marketHandlers = [
  http.get(`${MARKET}/environments`, () => HttpResponse.json(environments)),
  http.get(`${MARKET}/environments/:id/ticks`, ({ params, request }) =>
    params.id === replay.environment.id
      ? HttpResponse.json(tickPage(replay.items, new URL(request.url)), {
          headers: { 'X-Source-Fingerprint': replay.environment.source_fingerprint },
        })
      : problem(404, 'No environment has this id.', 'urn:quantsim:problem:not-found'),
  ),
  http.get(`${MARKET}/instruments/:id/candles`, ({ params, request }) => {
    const url = new URL(request.url)
    const interval = (url.searchParams.get('interval') ?? 'daily') as Interval
    const from = url.searchParams.get('from')
    const to = url.searchParams.get('to')
    const recorded = recordedDailyCandles(params.id as string)
    if (!recorded) return HttpResponse.json(candles(100))
    const inWindow = recorded.filter((c) => (!from || c.session_date >= from) && (!to || c.session_date <= to))
    const items = fold(inWindow, interval)
    return HttpResponse.json({
      interval,
      start: items[0]?.period_start ?? null,
      end: items.at(-1)?.session_date ?? null,
      items,
    })
  }),
  http.post(`${MARKET}/correlations`, () => HttpResponse.json(correlation)),
  // no replay session yet: the first Play starts one
  http.get(`${MARKET}/replay-sessions`, () => HttpResponse.json([])),
]
