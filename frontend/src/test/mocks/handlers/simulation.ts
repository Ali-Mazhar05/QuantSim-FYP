import { http, HttpResponse } from 'msw'
import type { SimulationComponents } from '../../../services/generated'
import { synthetic } from '../fixtures/recorded'
import {
  BASE_RUN,
  RUNNING_RUN,
  STRESSED_RUN,
  baseRun,
  calibrations,
  gbmFit,
  quantiles,
  runLimits,
  runningRun,
  runs,
  scenarios,
  stressedRun,
} from '../fixtures/simulation'
import { tickPage } from './market'
import { SIMULATION, problem } from './common'

type CalibrationCreate = SimulationComponents['schemas']['CalibrationCreate']

const byId = { [BASE_RUN]: baseRun, [STRESSED_RUN]: stressedRun, [RUNNING_RUN]: runningRun }
const PROBLEM = { 'Content-Type': 'application/problem+json' }

/**
 * POST /calibrations refused at once: the window holds fewer market sessions than the model needs
 * (61 for GBM and OU, which is 60 daily returns; 501 for Merton). HTTP 422 insufficient_history.
 */
export function insufficientHistory(body: CalibrationCreate, sessions: number, required = 61) {
  const reason = `${sessions} sessions in the window; at least ${required} are needed`
  return HttpResponse.json(
    {
      type: 'urn:quantsim:problem:insufficient-history',
      title: 'Not enough history',
      status: 422,
      detail: reason,
      code: 'insufficient_history',
      reason,
      instrument_id: body.instrument_id,
      model: body.model,
      sessions,
      required_sessions: required,
    },
    { status: 422, headers: PROBLEM },
  )
}

/** GET /calibrations/{id} of a job that refused: HTTP 422 with the refusal's code and reason. */
export function calibrationRefused(
  calibrationId: string,
  refusal: { code: string; reason: string; instrument_id: string; model: string },
) {
  return HttpResponse.json(
    {
      type: `urn:quantsim:problem:${refusal.code.replaceAll('_', '-')}`,
      title: 'Calibration refused',
      status: 422,
      detail: refusal.reason,
      calibration_id: calibrationId,
      ...refusal,
    },
    { status: 422, headers: PROBLEM },
  )
}

/**
 * The simulation service's default answers. Path ticks are the recorded synthetic_ticks.json
 * (contracts/fixtures); everything else has no recorded answer and is a hand-written fixture.
 * Tests override per case.
 */
export const simulationHandlers = [
  http.get(`${SIMULATION}/limits`, () => HttpResponse.json(runLimits)),
  http.get(`${SIMULATION}/runs`, () => HttpResponse.json({ items: runs, next_cursor: null })),
  http.get(`${SIMULATION}/runs/:id`, ({ params }) => {
    const run = byId[params.id as keyof typeof byId]
    return run ? HttpResponse.json(run) : problem(404, 'No run has this id.', 'urn:quantsim:problem:not-found')
  }),
  http.get(`${SIMULATION}/runs/:id/quantiles`, ({ params }) =>
    HttpResponse.json(quantiles(params.id as string, params.id === STRESSED_RUN ? 0.8 : 1)),
  ),
  http.get(`${SIMULATION}/runs/:id/ticks`, ({ params, request }) => {
    if (params.id !== synthetic.run.id) return problem(404, 'No run has this id.', 'urn:quantsim:problem:not-found')
    const url = new URL(request.url)
    const path = synthetic.paths.find((p) => String(p.path_index) === url.searchParams.get('path'))
    if (!path) return problem(422, `path: 0 to ${synthetic.run.n_paths - 1}`, 'urn:quantsim:problem:validation')
    return HttpResponse.json(tickPage(path.items, url), {
      headers: { 'X-Source-Fingerprint': synthetic.run.source_fingerprint },
    })
  }),
  http.get(`${SIMULATION}/calibrations`, () => HttpResponse.json({ items: calibrations, next_cursor: null })),
  // a new calibration fits at once: answered 202 already succeeded, so no test waits for a poll
  http.post(`${SIMULATION}/calibrations`, async ({ request }) => {
    const body = (await request.json()) as CalibrationCreate
    return HttpResponse.json(
      {
        ...calibrations[0],
        id: crypto.randomUUID(),
        calibration: { ...gbmFit, ...body, symbol: null },
      },
      { status: 202 },
    )
  }),
  http.get(`${SIMULATION}/calibrations/:id`, ({ params }) => {
    const found = calibrations.find((c) => c.id === params.id)
    return found
      ? HttpResponse.json(found)
      : problem(404, 'No calibration or calibration job has this id.', 'urn:quantsim:problem:not-found')
  }),
  http.get(`${SIMULATION}/scenarios`, () => HttpResponse.json(scenarios)),
]
