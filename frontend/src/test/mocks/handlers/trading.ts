import { http, HttpResponse } from 'msw'
import {
  RAN_PORTFOLIO_ID,
  STRATEGY_ID,
  demoEnvironment,
  freshPortfolio,
  metrics,
  ranPortfolio,
  strategy,
  tradeLog,
  valueSeries,
} from '../fixtures/trading'
import { problem } from './common'

// Any origin, so the tests do not depend on the configured API address
export const TRADING = '*/api/trading'

const portfolios = [ranPortfolio, freshPortfolio]

export const tradingHandlers = [
  http.get(`${TRADING}/strategies`, () => HttpResponse.json([strategy])),
  http.get(`${TRADING}/strategies/:id`, ({ params }) =>
    params.id === STRATEGY_ID ? HttpResponse.json(strategy) : problem(404, 'No strategy has this id.'),
  ),
  http.get(`${TRADING}/portfolios`, () => HttpResponse.json(portfolios)),
  http.get(`${TRADING}/portfolios/:id`, ({ params }) => {
    const found = portfolios.find((p) => p.id === params.id)
    return found ? HttpResponse.json(found) : problem(404, 'No portfolio has this id.')
  }),
  http.get(`${TRADING}/portfolios/:id/metrics`, ({ params }) =>
    params.id === RAN_PORTFOLIO_ID ? HttpResponse.json(metrics) : problem(404, 'This portfolio has not run.'),
  ),
  http.get(`${TRADING}/portfolios/:id/events`, ({ params, request }) => {
    const query = new URL(request.url).searchParams
    const after = Number(query.get('after_seq') ?? '0')
    const limit = Number(query.get('limit') ?? '500')
    const log = params.id === RAN_PORTFOLIO_ID ? tradeLog : []
    const items = log.filter((e) => e.seq > after).slice(0, limit)
    const last = items[items.length - 1]
    return HttpResponse.json({ items, next_cursor: last && last.seq < log.length ? last.seq : null })
  }),
  http.get(`${TRADING}/portfolios/:id/value-series`, ({ params }) =>
    HttpResponse.json(params.id === RAN_PORTFOLIO_ID ? valueSeries : []),
  ),
  http.get(`${TRADING}/portfolios/:id/ensembles`, () => HttpResponse.json([])),
  http.get(`${TRADING}/portfolios/:id/runs/:job`, () => problem(404, 'No run has this id.')),
  http.get(`${TRADING}/demo-environments`, () => HttpResponse.json([demoEnvironment])),
]
