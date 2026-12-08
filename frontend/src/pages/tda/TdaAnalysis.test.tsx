import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { delay, http, HttpResponse } from 'msw'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useDemoStore } from '../../demo/demoState'
import QueryProvider from '../../hooks/QueryProvider'
import { COMPLEX_DEBOUNCE_MS } from '../../hooks/useTda'
import { clearSession } from '../../services/api/client'
import type { Complex } from '../../services/api/risk'
import { account } from '../../test/fakeBackend'
import { MARKET, RISK, problem } from '../../test/mocks/handlers'
import { ANALYSIS_ID, SYMBOLS, WINDOW_IDS, analysis, windows } from '../../test/mocks/handlers/risk'
import { server, setupMockServer } from '../../test/mocks/server'
import type { Role } from '../../types'
import TdaAnalysis from './TdaAnalysis'

// C-NFR-15: the TDA page on the mock backend, one test per state of file 07 section 5
setupMockServer()

const ANALYSES = `${RISK}/tda/analyses`
const ONE = `${ANALYSES}/:id`
const BETTI = `${ONE}/windows/:wid/betti`

// The stored Betti curves (C-FR-16). The shared mock backend has no betti route, so this file
// serves one: a five-point grid per analysed window, with window 3 and window 5 different so a
// test can tell which window's row was drawn.
const GRID = [0, 0.5, 1, 1.5, 2]
const BETTI_ROWS: Record<string, { beta0: number[]; beta1: number[] }> = {
  [WINDOW_IDS[3]]: { beta0: [8, 6, 2, 1, 1], beta1: [0, 0, 1, 0, 0] },
  [WINDOW_IDS[5]]: { beta0: [8, 8, 4, 2, 2], beta1: [0, 1, 2, 0, 0] },
}
const bettiRequests: string[] = []
const storedBetti = http.get(BETTI, ({ params }) => {
  const wid = params.wid as string
  bettiRequests.push(wid)
  const row = BETTI_ROWS[wid] ?? { beta0: [8, 1, 1, 1, 1], beta1: [0, 0, 0, 0, 0] }
  return HttpResponse.json({ window_id: wid, grid: GRID, ...row })
})

const COMPLEX = `${ONE}/windows/:wid/complex`

// The complex at a scale ε (C-FR-23). The shared mock backend has no complex route either, so this
// file serves the complexes the tests ask for, computed once by qs_risk.domain.tda.filtration
// complex_at from the shared fixture's distance matrices: each analysed window at its default ε (the
// birth of its most persistent loop), and windows 3 and 5 at 1.3. The fixture rounds to 6 decimals,
// which single precision can round up; stored rows hold single-precision values exactly, so these
// were computed at each birth as single precision holds it. Any other scale is a 404, so a test
// fails if the page reads a scale it should not.
const COMPLEXES: Record<string, Omit<Complex, 'window_id' | 'symbols'>> = {
  [`${WINDOW_IDS[1]}@1.305598`]: {"scale": 1.305598, "edges": [[0, 4], [0, 5], [0, 6], [1, 2], [1, 7], [2, 6], [2, 7], [3, 4], [3, 5], [4, 5], [4, 6], [5, 6], [5, 7]], "triangles": [[0, 4, 5], [0, 4, 6], [0, 5, 6], [1, 2, 7], [3, 4, 5], [4, 5, 6]], "components": 1, "loops": [{"birth": 1.305598, "death": 1.320742, "cycle": [6, 2, 7, 5]}]},
  [`${WINDOW_IDS[2]}@1.250082`]: {"scale": 1.250082, "edges": [[0, 1], [0, 4], [1, 3], [1, 4], [1, 7], [2, 3], [2, 6], [2, 7], [3, 5], [3, 6], [4, 7], [5, 6], [5, 7], [6, 7]], "triangles": [[0, 1, 4], [1, 4, 7], [2, 3, 6], [2, 6, 7], [3, 5, 6], [5, 6, 7]], "components": 1, "loops": [{"birth": 1.250082, "death": 1.256446, "cycle": [3, 1, 7, 2]}]},
  [`${WINDOW_IDS[3]}@1.322626`]: {"scale": 1.322626, "edges": [[0, 2], [0, 4], [0, 6], [1, 3], [1, 4], [1, 6], [2, 4], [2, 5], [2, 7], [3, 4], [3, 6], [4, 5], [4, 6], [6, 7]], "triangles": [[0, 2, 4], [0, 4, 6], [1, 3, 4], [1, 3, 6], [1, 4, 6], [2, 4, 5], [3, 4, 6]], "components": 1, "loops": [{"birth": 1.322626, "death": 1.3457, "cycle": [7, 2, 0, 6]}]},
  [`${WINDOW_IDS[4]}@0.654357`]: {"scale": 0.654357, "edges": [[1, 2], [1, 6], [2, 5], [2, 6], [2, 7], [3, 5], [3, 7], [6, 7]], "triangles": [[1, 2, 6], [2, 6, 7]], "components": 3, "loops": [{"birth": 0.654357, "death": 0.700286, "cycle": [5, 2, 7, 3]}]},
  [`${WINDOW_IDS[5]}@1.116482`]: {"scale": 1.116482, "edges": [[1, 4], [3, 5], [3, 7], [4, 5], [4, 7]], "triangles": [], "components": 4, "loops": [{"birth": 1.116482, "death": 1.13792, "cycle": [7, 3, 5, 4]}]},
  [`${WINDOW_IDS[5]}@1.3`]: {"scale": 1.3, "edges": [[0, 1], [0, 2], [0, 3], [0, 4], [0, 5], [0, 6], [0, 7], [1, 2], [1, 3], [1, 4], [1, 5], [1, 7], [2, 3], [2, 4], [2, 5], [2, 7], [3, 4], [3, 5], [3, 6], [3, 7], [4, 5], [4, 7], [5, 6], [5, 7], [6, 7]], "triangles": [[0, 1, 2], [0, 1, 3], [0, 1, 4], [0, 1, 5], [0, 1, 7], [0, 2, 3], [0, 2, 4], [0, 2, 5], [0, 2, 7], [0, 3, 4], [0, 3, 5], [0, 3, 6], [0, 3, 7], [0, 4, 5], [0, 4, 7], [0, 5, 6], [0, 5, 7], [0, 6, 7], [1, 2, 3], [1, 2, 4], [1, 2, 5], [1, 2, 7], [1, 3, 4], [1, 3, 5], [1, 3, 7], [1, 4, 5], [1, 4, 7], [1, 5, 7], [2, 3, 4], [2, 3, 5], [2, 3, 7], [2, 4, 5], [2, 4, 7], [2, 5, 7], [3, 4, 5], [3, 4, 7], [3, 5, 6], [3, 5, 7], [3, 6, 7], [4, 5, 7], [5, 6, 7]], "components": 1, "loops": []},
  [`${WINDOW_IDS[3]}@1.3`]: {"scale": 1.3, "edges": [[0, 2], [0, 6], [1, 3], [1, 4], [1, 6], [2, 4], [2, 5], [3, 4], [3, 6], [4, 5], [6, 7]], "triangles": [[1, 3, 4], [1, 3, 6], [2, 4, 5]], "components": 1, "loops": [{"birth": 1.288518, "death": 1.307399, "cycle": [6, 0, 2, 5, 4, 1]}]},
}
const complexRequests: string[] = []
const storedComplex = http.get(COMPLEX, ({ params, request }) => {
  const wid = params.wid as string
  const key = `${wid}@${Number(new URL(request.url).searchParams.get('scale'))}`
  complexRequests.push(key)
  const found = COMPLEXES[key]
  const symbols = windows.find((w) => w.id === wid)?.symbols ?? SYMBOLS
  return found
    ? HttpResponse.json({ window_id: wid, symbols, ...found })
    : problem(404, `No complex in this test for ${key}.`, 'urn:quantsim:problem:not-found')
})

function renderPage(role: Role = 'Analyst') {
  useDemoStore.getState().startSession(account(role))
  return render(
    <MemoryRouter initialEntries={['/risk/tda-analysis']}>
      <QueryProvider>
        <Routes>
          <Route path="/risk/tda-analysis" element={<TdaAnalysis />} />
        </Routes>
      </QueryProvider>
    </MemoryRouter>,
  )
}

beforeEach(() => {
  clearSession()
  bettiRequests.length = 0
  complexRequests.length = 0
  server.use(storedBetti, storedComplex)
})
afterEach(() => useDemoStore.getState().logout())

/** One analysis in the list and behind its id, with the given changes. */
function serve(over: Partial<typeof analysis>, windowRows = windows) {
  const row = { ...analysis, ...over }
  server.use(
    http.get(ANALYSES, () => HttpResponse.json({ items: [row], next_cursor: null })),
    http.get(ONE, () => HttpResponse.json(row)),
    http.get(`${ONE}/windows`, () => HttpResponse.json({ items: windowRows, next_cursor: null })),
  )
}

const instrument = (symbol: string) => ({
  id: `id-${symbol.toLowerCase()}`,
  symbol,
  name: symbol,
  sector: 'Technology',
  price: '100.00000000',
  change_pct: '0.5',
  status: 'active',
  exchange: 'XNAS',
  asset_class: 'equity',
})

/** The stage buttons, in order: each opens the next stage. */
const NEXT = [
  'Next: Rolling Correlation',
  'Next: Distance Matrix',
  'Build Complex',
  'Compute Persistent Homology',
  'Generate Persistence Landscape',
  'View Topology Signal',
]

async function openStage(stage: number) {
  for (const name of NEXT.slice(0, stage)) await userEvent.click(await screen.findByRole('button', { name }))
}

describe('TDA page states', () => {
  it('loading: shows the loading text while the analyses are read', async () => {
    server.use(
      http.get(ANALYSES, async () => {
        await delay('infinite')
        return HttpResponse.json({ items: [], next_cursor: null })
      }),
    )
    renderPage()
    expect(await screen.findByTestId('loading')).toHaveTextContent('Loading analyses…')
  })

  it('empty, with run_tda: shows the start form and starts an analysis with one key', async () => {
    let started = false
    const posted: { body: unknown; key: string | null }[] = []
    server.use(
      http.get(ANALYSES, () => HttpResponse.json({ items: started ? [analysis] : [], next_cursor: null })),
      http.get(`${MARKET}/instruments`, () => HttpResponse.json(SYMBOLS.map(instrument))),
      http.post(ANALYSES, async ({ request }) => {
        posted.push({ body: await request.json(), key: request.headers.get('Idempotency-Key') })
        started = true
        return HttpResponse.json({ id: ANALYSIS_ID, job_id: 'job-1' }, { status: 202 })
      }),
    )
    renderPage('Analyst')
    const form = await screen.findByTestId('tda-start-form')
    await within(form).findByRole('button', { name: 'AAPL' })
    expect(within(form).getByRole('button', { name: 'Start Analysis' })).toBeDisabled()
    expect(within(form).getByText('Pick at least 8 instruments (0 picked).')).toBeInTheDocument()
    expect(within(form).getByLabelText('Window')).toHaveValue(60)
    expect(within(form).getByLabelText('Step')).toHaveValue(5)

    for (const symbol of SYMBOLS) await userEvent.click(within(form).getByRole('button', { name: symbol }))
    await userEvent.click(within(form).getByRole('button', { name: 'Start Analysis' }))

    await waitFor(() => expect(posted).toHaveLength(1))
    expect(posted[0].key).toMatch(/[0-9a-f-]{36}/)
    expect(posted[0].body).toMatchObject({
      instrument_ids: SYMBOLS.map((s) => `id-${s.toLowerCase()}`),
      window_length: 60,
      step: 5,
    })
    // The new analysis opens: its basket is the first stage
    expect(await screen.findByTestId('basket')).toHaveTextContent('AAPL')
  })

  it('empty, without run_tda: says no analysis has been run and offers no form', async () => {
    server.use(http.get(ANALYSES, () => HttpResponse.json({ items: [], next_cursor: null })))
    renderPage('Viewer')
    expect(await screen.findByText('No analysis has been run yet')).toBeInTheDocument()
    expect(screen.queryByTestId('tda-start-form')).not.toBeInTheDocument()
  })

  it('running: shows windows_done of windows_total, and the stages once a window is stored', async () => {
    serve({ status: 'running', windows_done: 3, windows_total: 6, finished_at: null }, windows.slice(0, 3))
    renderPage()
    const progress = await screen.findByTestId('analysis-progress')
    expect(progress).toHaveTextContent('3 / 6 windows')
    // Windows 0 to 2 are stored; the default is the latest analysed one, #2
    expect(await screen.findByTestId('basket')).toBeInTheDocument()
    expect(screen.getByLabelText('Window')).toHaveValue(WINDOW_IDS[2])
  })

  it('failed: shows the failure reason as a status, not an alert', async () => {
    serve({ status: 'failed', failure_reason: 'No prices for XOM in the range.', windows_done: 0 }, [])
    renderPage()
    expect(await screen.findByTestId('analysis-failed')).toHaveTextContent('No prices for XOM in the range.')
    expect(screen.getByTestId('analysis-failed')).toHaveAttribute('role', 'status')
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('data: opens the newest analysis on its latest analysed window', async () => {
    renderPage()
    const basket = await screen.findByTestId('basket')
    for (const symbol of SYMBOLS) expect(basket).toHaveTextContent(symbol)
    expect(screen.getByLabelText('Analysis')).toHaveValue(ANALYSIS_ID)
    expect(screen.getByLabelText('Window')).toHaveValue(WINDOW_IDS[5])
    expect(screen.queryByTestId('window-skipped')).not.toBeInTheDocument()
  })

  it('skipped window: shows its reason and reads no artifact for it', async () => {
    const read: string[] = []
    server.events.on('request:start', ({ request }) => read.push(new URL(request.url).pathname))
    renderPage()
    await screen.findByTestId('basket')
    await userEvent.selectOptions(screen.getByLabelText('Window'), WINDOW_IDS[0])
    expect(await screen.findByTestId('window-skipped')).toHaveTextContent(
      '7 assets with a defined correlation, at least 8 needed',
    )
    // XOM was dropped from this window: greyed, with its reason
    expect(within(screen.getByTestId('basket')).getByText('XOM')).toHaveAttribute(
      'title',
      'Dropped from this window: insufficient_observations',
    )
    await openStage(1)
    expect(screen.getByText(/the window was skipped/)).toBeInTheDocument()
    expect(read.some((path) => path.includes(`/windows/${WINDOW_IDS[0]}/`))).toBe(false)
    server.events.removeAllListeners()
  })

  it('error: shows the message and reads again on retry', async () => {
    let calls = 0
    server.use(
      http.get(ANALYSES, () => {
        calls += 1
        return calls === 1
          ? problem(503, 'The risk service is unavailable.')
          : HttpResponse.json({ items: [analysis], next_cursor: null })
      }),
    )
    renderPage()
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByTestId('basket')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('403: shows the forbidden state and never a retry button', async () => {
    server.use(http.get(ANALYSES, () => problem(403, 'Your role cannot read analyses.', 'urn:quantsim:problem:forbidden')))
    renderPage()
    expect(await screen.findByTestId('forbidden')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })
})

describe('TDA page roles and stages', () => {
  it('a viewer can open the page and has no start control', async () => {
    renderPage('Viewer')
    expect(await screen.findByTestId('basket')).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: 'Topological Market Structure Analysis' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'New Analysis' })).not.toBeInTheDocument()
    expect(screen.queryByTestId('tda-start-form')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Start Analysis' })).not.toBeInTheDocument()
  })

  it('an analyst opens the start form from the New Analysis button', async () => {
    server.use(http.get(`${MARKET}/instruments`, () => HttpResponse.json(SYMBOLS.map(instrument))))
    renderPage('Analyst')
    await userEvent.click(await screen.findByRole('button', { name: 'New Analysis' }))
    expect(await screen.findByTestId('tda-start-form')).toBeInTheDocument()
  })

  it('each stage shows the artifact the server sent', async () => {
    renderPage()
    await screen.findByTestId('basket')

    // Stage 2: ρ(AAPL, MSFT) = 0.286819, and the subtitle from the analysis
    await openStage(1)
    expect(await screen.findAllByText('0.29')).not.toHaveLength(0)
    expect(screen.getByText(/Window: 60 sessions · Step: 5 sessions · 2025-01-02–2025-04-30/)).toBeInTheDocument()
    expect(screen.getByText('ρ derived from the stored distance, ρ = 1 − D²/2')).toBeInTheDocument()

    // Stage 3: D(AAPL, MSFT) = 1.194304
    await userEvent.click(screen.getByRole('button', { name: 'Next: Distance Matrix' }))
    expect(await screen.findAllByText('1.19')).not.toHaveLength(0)

    // Stage 4: the threshold starts at the birth of the most persistent loop, 1.116482
    await userEvent.click(screen.getByRole('button', { name: 'Build Complex' }))
    expect(await screen.findByTestId('threshold-default')).toHaveTextContent('Starts at 1.116')
    expect(screen.getByTestId('threshold-value')).toHaveTextContent('1.12')
    const slider = screen.getByRole('slider')
    expect(slider).toHaveAttribute('max', '2')

    // Stage 5: 7 finite components, 3 loops and the essential class
    await userEvent.click(screen.getByRole('button', { name: 'Compute Persistent Homology' }))
    expect(await screen.findByTestId('diagram-counts')).toHaveTextContent(
      '7 components (H0) and 3 loops (H1), plus 1 component that never dies',
    )

    // Stage 6: the stored norms of window 5
    await userEvent.click(screen.getByRole('button', { name: 'Generate Persistence Landscape' }))
    expect(await screen.findByTestId('landscape-norms')).toHaveTextContent('L1 0.000119 · L2 0.000945')

    // Stage 7: the stored score, and the latest flagged window (#4, 2025-04-23) on the timeline
    await userEvent.click(screen.getByRole('button', { name: 'View Topology Signal' }))
    expect(await screen.findByTestId('score')).toHaveTextContent('23.5')
    expect(screen.getByTestId('flag-sentence')).toHaveTextContent('This window is not flagged as a regime transition')
    // ShiftTimeline draws its label as "↑ {label}"
    expect(screen.getByText(/Topology shift 2025-04-23/)).toBeInTheDocument()
  })

  it('a window without a score shows the reason and no badge', async () => {
    renderPage()
    await screen.findByTestId('basket')
    await userEvent.selectOptions(screen.getByLabelText('Window'), WINDOW_IDS[2])
    await openStage(6)
    expect(await screen.findByTestId('score-reason')).toHaveTextContent('No score for this window: insufficient history')
    expect(screen.queryByTestId('score')).not.toBeInTheDocument()
  })
})

describe('TDA page Betti curves (stage 5)', () => {
  /** Open the newest analysis on its default window (#5) and go to the Persistence Diagram stage. */
  async function openHomology() {
    renderPage()
    await screen.findByTestId('basket')
    await openStage(4)
    return screen.findByTestId('betti-section')
  }

  it('draws the β0 and β1 curves the server stored for the selected window', async () => {
    const section = await openHomology()
    const b0 = await within(section).findByTestId('betti-beta0-path')
    // ε 0..2 maps to x 32..592; β0 peaks at 8 (row 0..90), β1 at 2 (row 112..202). Steps hold each value to the next ε.
    expect(b0).toHaveAttribute('d', 'M 32.0 0.0 H 172.0 V 0.0 H 312.0 V 45.0 H 452.0 V 67.5 H 592.0 V 67.5')
    expect(within(section).getByTestId('betti-beta1-path')).toHaveAttribute(
      'd',
      'M 32.0 202.0 H 172.0 V 157.0 H 312.0 V 112.0 H 452.0 V 202.0 H 592.0 V 202.0',
    )
    expect(within(section).getByTestId('betti-beta0-max')).toHaveTextContent('8')
    expect(within(section).getByTestId('betti-beta1-max')).toHaveTextContent('2')
    expect(within(section).getByText('ε = 0')).toBeInTheDocument()
    expect(within(section).getByText('ε = 2')).toBeInTheDocument()
    expect(within(section).getByText(/alive at each of the 5 filtration values/)).toBeInTheDocument()
    expect(bettiRequests).toEqual([WINDOW_IDS[5]])
  })

  it('reads the Betti row of another window when the window changes', async () => {
    const section = await openHomology()
    await within(section).findByTestId('betti-beta0-path')
    await userEvent.selectOptions(screen.getByLabelText('Window'), WINDOW_IDS[3])
    // Window 3: β1 is 1 only on [1, 1.5), so its axis tops at 1 and the step rises to the top there
    await waitFor(() =>
      expect(screen.getByTestId('betti-beta1-path')).toHaveAttribute(
        'd',
        'M 32.0 202.0 H 172.0 V 202.0 H 312.0 V 112.0 H 452.0 V 202.0 H 592.0 V 202.0',
      ),
    )
    expect(screen.getByTestId('betti-beta1-max')).toHaveTextContent('1')
    expect(bettiRequests).toContain(WINDOW_IDS[3])
  })

  it('reads no Betti curve before the stage opens, nor for a skipped window', async () => {
    renderPage()
    await screen.findByTestId('basket')
    await userEvent.selectOptions(screen.getByLabelText('Window'), WINDOW_IDS[0])
    await openStage(4)
    expect(screen.queryByTestId('betti-section')).not.toBeInTheDocument()
    expect(bettiRequests).toEqual([])
  })

  it('loading: shows the loading text while the Betti curves are read', async () => {
    server.use(
      http.get(BETTI, async () => {
        await delay('infinite')
        return HttpResponse.json({})
      }),
    )
    const section = await openHomology()
    expect(within(section).getByTestId('loading')).toHaveTextContent('Loading the Betti curves…')
    expect(within(section).queryByTestId('betti-curves')).not.toBeInTheDocument()
  })

  it('empty: says no curve is stored when the stored grid is empty', async () => {
    server.use(http.get(BETTI, ({ params }) => HttpResponse.json({ window_id: params.wid, grid: [], beta0: [], beta1: [] })))
    const section = await openHomology()
    expect(await within(section).findByTestId('betti-empty')).toHaveTextContent('No Betti curve is stored for this window.')
    expect(within(section).queryByTestId('betti-curves')).not.toBeInTheDocument()
  })

  it('error: shows the message and draws the curves after a retry', async () => {
    let calls = 0
    server.use(
      http.get(BETTI, ({ params }) => {
        calls += 1
        return calls === 1
          ? problem(503, 'The risk service is unavailable.')
          : HttpResponse.json({ window_id: params.wid, grid: GRID, ...BETTI_ROWS[WINDOW_IDS[5]] })
      }),
    )
    const section = await openHomology()
    expect(await within(section).findByRole('alert')).toBeInTheDocument()
    // The diagram above still shows: only the Betti read failed
    expect(screen.getByTestId('diagram-counts')).toBeInTheDocument()
    await userEvent.click(within(section).getByRole('button', { name: 'Retry' }))
    expect(await within(section).findByTestId('betti-curves')).toBeInTheDocument()
    expect(within(section).queryByRole('alert')).not.toBeInTheDocument()
  })

  it('403: shows the forbidden state for the Betti curves and no retry', async () => {
    server.use(http.get(BETTI, () => problem(403, 'Your role cannot read this.', 'urn:quantsim:problem:forbidden')))
    const section = await openHomology()
    expect(await within(section).findByTestId('forbidden')).toBeInTheDocument()
    expect(within(section).queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })
})

describe('TDA page filtration scale ε (C-FR-23)', () => {
  const W3 = WINDOW_IDS[3]
  const W5 = WINDOW_IDS[5]

  async function openAt(stage: number) {
    renderPage()
    await screen.findByTestId('basket')
    await openStage(stage)
  }

  it('the complex stage draws the complex the service computed at the default ε, with its live loop', async () => {
    await openAt(3)
    expect(await screen.findByTestId('complex-summary')).toHaveTextContent(
      'At ε = 1.116: 5 edges, 0 filled triangles, 4 components (β0) and 1 loop (β1).',
    )
    // cycle [7, 3, 5, 4], starting with the edge SPY–AMZN that created the loop
    expect(screen.getByTestId('loop-list')).toHaveTextContent(
      'Loop 1: SPY → AMZN → JPM → GOOGL → SPY · born at 1.116, filled in at 1.138',
    )
    expect(screen.getAllByTestId('complex-edge')).toHaveLength(5)
    expect(screen.getAllByTestId('loop-edge')).toHaveLength(4)
    expect(screen.queryAllByTestId('complex-triangle')).toHaveLength(0)
    expect(complexRequests).toEqual([`${W5}@1.116482`])
  })

  it('before ε is moved, each window starts at its own default', async () => {
    await openAt(3)
    await screen.findByTestId('complex-summary')
    await userEvent.selectOptions(screen.getByLabelText('Window'), W3)
    await waitFor(() => expect(screen.getByTestId('threshold-value')).toHaveTextContent('1.32'))
    expect(screen.getByTestId('threshold-default')).toHaveTextContent('Starts at 1.323')
    expect(await screen.findByText(/At ε = 1.323: 14 edges, 7 filled triangles/)).toBeInTheDocument()
    expect(complexRequests).toContain(`${W3}@1.322626`)
  })

  it('a moved ε reads the complex at that scale and is kept when the window changes', async () => {
    await openAt(3)
    await screen.findByTestId('complex-summary')
    fireEvent.change(screen.getByRole('slider'), { target: { value: '1.3' } })
    expect(screen.getByTestId('threshold-value')).toHaveTextContent('1.30')
    expect(await screen.findByText(/At ε = 1.300: 25 edges, 41 filled triangles, 1 component \(β0\) and 0 loops/)).toBeInTheDocument()
    expect(screen.getByTestId('no-loop')).toHaveTextContent('No loop is alive at this scale.')
    expect(screen.getByTestId('threshold-default')).toHaveTextContent(
      "Set by you, and kept across windows. This window's default is 1.116",
    )

    await userEvent.selectOptions(screen.getByLabelText('Window'), W3)
    expect(await screen.findByText(/At ε = 1.300: 11 edges, 3 filled triangles/)).toBeInTheDocument()
    expect(screen.getByTestId('threshold-value')).toHaveTextContent('1.30')
    expect(screen.getByTestId('loop-list')).toHaveTextContent('XOM → AAPL → NVDA → JPM → GOOGL → MSFT → XOM')
    expect(complexRequests).toEqual([`${W5}@1.116482`, `${W5}@1.3`, `${W3}@1.3`])

    await userEvent.click(screen.getByRole('button', { name: "Use this window's default" }))
    expect(screen.getByTestId('threshold-value')).toHaveTextContent('1.32')
    expect(screen.getByTestId('threshold-default')).toHaveTextContent('Starts at 1.323')
    expect(await screen.findByText(/At ε = 1.323: 14 edges/)).toBeInTheDocument()
  })

  it('the homology stage shows the loops alive at ε and marks ε on the diagram and the Betti curves', async () => {
    await openAt(4)
    const complex = await screen.findByTestId('homology-complex')
    expect(await within(complex).findByTestId('loop-list')).toHaveTextContent('SPY → AMZN → JPM → GOOGL → SPY')
    expect(screen.getByTestId('scale-slider')).toBeInTheDocument()
    expect(screen.getByTestId('diagram-epsilon')).toBeInTheDocument()
    // alive at 1.116482: the 3 components dying after it (H0) and the loop born at it (H1)
    expect(document.querySelectorAll('[data-alive="true"]')).toHaveLength(4)
    expect(await screen.findByTestId('betti-epsilon')).toBeInTheDocument()
  })

  it('the landscape stage marks ε and reads λ1 to λ5 at the grid point nearest it', async () => {
    await openAt(5)
    expect(await screen.findByTestId('landscape-marker')).toHaveTextContent('ε = 1.12')
    // ε is the loop's birth, where its tent is still flat
    expect(screen.getByTestId('landscape-at-epsilon')).toHaveTextContent('At ε ≈ 1.116: λ1 0 · λ2 0 · λ3 0 · λ4 0 · λ5 0')
    fireEvent.change(screen.getByRole('slider'), { target: { value: '1.13' } })
    expect(screen.getByTestId('landscape-at-epsilon')).toHaveTextContent(
      'At ε ≈ 1.126: λ1 0.00915 · λ2 0.00045 · λ3 0 · λ4 0 · λ5 0',
    )
    // the landscape stage draws no complex, so moving ε there reads none (once the slider settles)
    await new Promise((resolve) => setTimeout(resolve, 2 * COMPLEX_DEBOUNCE_MS))
    expect(complexRequests.filter((key) => key.endsWith('@1.13'))).toEqual([])
  })

  it('error: shows the message and draws the complex after a retry', async () => {
    let calls = 0
    server.use(
      http.get(COMPLEX, ({ params }) => {
        calls += 1
        return calls === 1
          ? problem(503, 'The risk service is unavailable.')
          : HttpResponse.json({ window_id: params.wid, symbols: SYMBOLS, ...COMPLEXES[`${W5}@1.116482`] })
      }),
    )
    await openAt(3)
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByTestId('complex-summary')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('reads no complex for a skipped window', async () => {
    renderPage()
    await screen.findByTestId('basket')
    await userEvent.selectOptions(screen.getByLabelText('Window'), WINDOW_IDS[0])
    await openStage(4)
    expect(screen.queryByTestId('scale-slider')).not.toBeInTheDocument()
    expect(complexRequests).toEqual([])
  })
})
