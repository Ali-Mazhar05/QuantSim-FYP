// Lane C's step in the DEV gate (task 11b, C-FR-16) and in the TEST demo spine: the TDA page on a real analysis of the
// risk service. Through the API it finds a succeeded analysis of the live check's eight names
// at window 60 and step 5 (every DEV deploy's risk live check leaves one), or starts one over
// the last 18 months and waits up to 120 s; it never waits for a 40-name run. Then it opens the
// page, selects that analysis, steps through the seven stages checking each chart has drawn
// what the API stored or computed for the chosen window, checks the complex drawn at the analysis
// default ε and at a moved ε is the one the API computes, checks the regime-shift score shown is
// the API's at the default ε (C-FR-24), and checks the Risk Analysis page's TDA card shows it.
//
// The viewer rules are proved by the page's unit tests (src/pages/tda/TdaAnalysis.test.tsx).

import { expect, test, type APIRequestContext, type Locator, type Page } from '@playwright/test'
import { apiBase, tokenFor } from './spine'
import { credentials, openInApp, signIn, watchPage } from './support'

const SYMBOLS = ['AAPL', 'MSFT', 'NVDA', 'AMZN', 'GOOGL', 'JPM', 'XOM', 'SPY']
const WINDOW_LENGTH = 60
const STEP = 5
const RANGE_DAYS = 548
const START_TIMEOUT_MS = 120_000

interface Analysis {
  id: string
  status: 'queued' | 'running' | 'succeeded' | 'failed'
  failure_reason: string | null
  instrument_ids: string[]
  window_length: number
  step: number
}

interface TdaWindow {
  id: string
  seq: number
  symbols: string[]
  skipped_reason: string | null
}

interface WindowSignal {
  window_id: string
  window_end: string
  loops: number | null
  landscape_distance: number | null
  flagged: boolean
  shift: number | null
  shift_reason: string | null
}

interface Signal {
  scale: number
  default_scale: number
  windows: WindowSignal[]
}

interface Complex {
  scale: number
  edges: number[][]
  triangles: number[][]
  components: number
  loops: { birth: number; death: number; cycle: number[] }[]
}

type Headers = Record<string, string>

const count = (k: number, one: string, many: string) => `${k} ${k === 1 ? one : many}`

/** The sentence the page writes under the complex. */
function summary(c: Complex): string {
  return (
    `At ε = ${c.scale.toFixed(3)}: ${count(c.edges.length, 'edge', 'edges')}, ` +
    `${count(c.triangles.length, 'filled triangle', 'filled triangles')}, ` +
    `${count(c.components, 'component', 'components')} (β0) and ${count(c.loops.length, 'loop', 'loops')} (β1).`
  )
}

async function getJson<T>(request: APIRequestContext, url: string, headers: Headers): Promise<T> {
  const response = await request.get(url, { headers })
  expect(response.status(), `GET ${url}: ${response.ok() ? '' : await response.text()}`).toBe(200)
  return (await response.json()) as T
}

/** The ids of the eight names among the market's active instruments, in order. */
async function basket(request: APIRequestContext, api: string, headers: Headers): Promise<string[]> {
  const listed = await getJson<{ id: string; symbol: string }[]>(
    request,
    `${api}/api/market/instruments?status=active`,
    headers,
  )
  const ids = new Map(listed.map((i) => [i.symbol, i.id]))
  const missing = SYMBOLS.filter((s) => !ids.has(s))
  expect(missing, 'the market has an active instrument for each of the eight names').toEqual([])
  return SYMBOLS.map((s) => ids.get(s) as string)
}

/** The newest succeeded analysis of exactly these names at 60/5, or a new one once it has succeeded. */
async function smallAnalysis(request: APIRequestContext, api: string, headers: Headers, ids: string[]): Promise<string> {
  const wanted = [...ids].sort().join(',')
  const listed = await getJson<{ items: Analysis[] }>(request, `${api}/api/risk/tda/analyses?limit=200`, headers)
  const found = listed.items.find(
    (a) =>
      a.status === 'succeeded' &&
      a.window_length === WINDOW_LENGTH &&
      a.step === STEP &&
      [...a.instrument_ids].sort().join(',') === wanted,
  )
  if (found) return found.id

  const end = new Date()
  const start = new Date(end.getTime() - RANGE_DAYS * 24 * 3600 * 1000)
  const started = await request.post(`${api}/api/risk/tda/analyses`, {
    headers: { ...headers, 'Idempotency-Key': `lane-c-tda-e2e-${crypto.randomUUID()}` },
    data: {
      instrument_ids: ids,
      start: start.toISOString().slice(0, 10),
      end: end.toISOString().slice(0, 10),
      window_length: WINDOW_LENGTH,
      step: STEP,
    },
  })
  expect(started.status(), `start an analysis: ${await started.text()}`).toBe(202)
  const { id } = (await started.json()) as { id: string }
  let analysis: Analysis | undefined
  await expect
    .poll(
      async () => {
        analysis = await getJson<Analysis>(request, `${api}/api/risk/tda/analyses/${id}`, headers)
        return analysis.status
      },
      { message: `analysis ${id} finishes within 120 s`, timeout: START_TIMEOUT_MS, intervals: [1_000, 2_000, 3_000] },
    )
    .toMatch(/^(succeeded|failed)$/)
  expect(analysis?.status, `analysis ${id} failed: ${analysis?.failure_reason}`).toBe('succeeded')
  return id
}

/** A stage's panel: the section under its title (the pipeline nav uses the same words, as buttons). */
function stagePanel(main: Locator, title: string): Locator {
  return main.locator('section').filter({ has: main.page().getByRole('heading', { name: title, exact: true }) })
}

/** The chart's own shapes: Lucide icons in the panel's buttons are SVGs too, so they are left out. */
function drawn(panel: Locator, shape: string): Locator {
  return panel.locator(`svg:not(.lucide) ${shape}`)
}

async function next(page: Page, name: string): Promise<void> {
  await page.getByRole('main').getByRole('button', { name, exact: true }).click()
}

/** Lane C's TDA step: shared by the DEV gate and the TEST demo spine (B-FR-21: the spine includes TDA). */
export async function laneCTda(page: Page, request: APIRequestContext): Promise<void> {
  const { username, password } = credentials()
  const api = await apiBase(request)
  const headers = { Authorization: `Bearer ${await tokenFor(request, api, username, password)}` }
  const watch = watchPage(page)
  const main = page.getByRole('main')

  await test.step('sign in', async () => {
    await signIn(page)
  })

  const analysisId = await test.step('find or start a small analysis through the API', async () => {
    return smallAnalysis(request, api, headers, await basket(request, api, headers))
  })

  // What the API holds for the window the page opens on (the latest analysed one), and every
  // window's signal at the analysis default ε
  const base = `${api}/api/risk/tda/analyses/${analysisId}`
  const windows = (await getJson<{ items: TdaWindow[] }>(request, `${base}/windows?limit=1000`, headers)).items
  const chosen = [...windows].reverse().find((w) => w.skipped_reason === null)
  expect(chosen, `analysis ${analysisId} has an analysed window`).toBeDefined()
  const tw = chosen as TdaWindow
  const artifact = <T>(kind: string) => getJson<T>(request, `${base}/windows/${tw.id}/${kind}`, headers)
  const distance = await artifact<{ symbols: string[] }>('distance')
  const diagram = await artifact<{ h0: number[][]; h1: number[][] }>('diagram')
  const signal = await getJson<Signal>(request, `${base}/signal`, headers)
  const epsilon = signal.default_scale
  const landscape = await artifact<{ levels: number[][]; l1: number; l2: number }>(`landscape?scale=${epsilon}`)
  const own = signal.windows.find((w) => w.window_id === tw.id)
  expect(own, `a signal row for window ${tw.seq}`).toBeDefined()
  const n = distance.symbols.length

  await test.step('open the page and select the analysis', async () => {
    await openInApp(page, '/risk/tda-analysis')
    await expect(main.getByRole('heading', { level: 1 })).toHaveText('Topological Market Structure Analysis')
    await main.getByLabel('Analysis', { exact: true }).selectOption(analysisId)
    await expect(main.getByLabel('Window', { exact: true })).toHaveValue(tw.id)
  })

  await test.step('1: returns, the basket of the analysis', async () => {
    const chips = main.getByTestId('basket')
    for (const symbol of SYMBOLS) await expect(chips).toContainText(symbol)
  })

  await test.step('2: rolling correlation, one cell per pair', async () => {
    await next(page, 'Next: Rolling Correlation')
    await expect(drawn(stagePanel(main, 'Rolling Correlation'), 'rect')).toHaveCount(n * n)
  })

  await test.step('3: distance matrix, one cell per pair', async () => {
    await next(page, 'Next: Distance Matrix')
    await expect(drawn(stagePanel(main, 'Distance Matrix'), 'rect')).toHaveCount(n * n)
  })

  await test.step('4: the Rips complex, one node per name, as the API computes it at ε', async () => {
    await next(page, 'Build Complex')
    const panel = stagePanel(main, 'Vietoris–Rips Complex')
    await expect(drawn(panel, 'circle')).toHaveCount(n)
    const slider = panel.getByRole('slider')
    await expect(slider).toBeVisible()
    // The page starts at the analysis default ε (C-FR-24), then at a scale the user picks
    for (const scale of [epsilon, 1.5]) {
      if (scale === 1.5) await slider.fill('1.5')
      const complex = await getJson<Complex>(request, `${base}/windows/${tw.id}/complex?scale=${scale}`, headers)
      await expect(panel.getByTestId('complex-summary')).toHaveText(summary(complex))
      await expect(panel.getByTestId('complex-edge')).toHaveCount(complex.edges.length)
      if (complex.loops.length > 0) await expect(panel.getByTestId('loop-list').getByRole('listitem')).toHaveCount(complex.loops.length)
      else await expect(panel.getByTestId('no-loop')).toBeVisible()
    }
    await panel.getByRole('button', { name: 'Use the analysis default' }).click()
  })

  await test.step('5: the persistence diagram, a point per stored pair', async () => {
    await next(page, 'Compute Persistent Homology')
    const panel = stagePanel(main, 'Persistence Diagram')
    const pairs = diagram.h0.length + diagram.h1.length
    await expect.poll(() => drawn(panel, 'circle').count()).toBeGreaterThanOrEqual(pairs)
    await expect(panel.getByTestId('diagram-counts')).toContainText(
      `${diagram.h0.length} components (H0) and ${diagram.h1.length} loops (H1)`,
    )
    // every stored loop is listed, and the first is drawn at its own birth, as the API computes it
    if (diagram.h1.length === 0) {
      await expect(panel.getByTestId('no-h1')).toBeVisible()
    } else {
      await expect(panel.getByTestId('loop-row')).toHaveCount(diagram.h1.length)
      await panel.getByRole('button', { name: 'Show loop 1', exact: true }).click()
      const birth = diagram.h1[0][0]
      const atBirth = await getJson<Complex>(request, `${base}/windows/${tw.id}/complex?scale=${birth}`, headers)
      await expect(panel.getByTestId('loop-view').getByTestId('complex-summary')).toHaveText(summary(atBirth))
    }
  })

  await test.step('6: the persistence landscape at ε, a curve per level and the API\'s norms', async () => {
    await next(page, 'Generate Persistence Landscape')
    const panel = stagePanel(main, 'Persistence Landscape')
    if (landscape.l1 === 0) {
      await expect(panel.getByTestId('landscape-empty')).toBeVisible()
    } else {
      await expect.poll(() => drawn(panel, 'path').count()).toBeGreaterThanOrEqual(landscape.levels.length)
      const norm = (v: number) => String(Number(v.toPrecision(4)))
      await expect(panel.getByTestId('landscape-norms')).toHaveText(`L1 ${norm(landscape.l1)} · L2 ${norm(landscape.l2)}`)
    }
  })

  const row = own as WindowSignal
  await test.step('7: the topology signal shows the API\'s regime-shift score at ε for the window', async () => {
    await next(page, 'View Topology Signal')
    const panel = stagePanel(main, 'Topology Signal')
    if (row.shift !== null) {
      await expect(panel.getByTestId('score')).toHaveText(`${row.shift.toFixed(1)} / 100`)
    } else {
      await expect(panel.getByTestId('score-reason')).toContainText(row.shift_reason ?? '')
    }
    // every window charted, the flagged ones marked, and the loop change behind this one's score
    await expect(panel.getByTestId('shift-window')).toHaveCount(signal.windows.length)
    await expect(panel.getByTestId('shift-flag')).toHaveCount(signal.windows.filter((w) => w.flagged).length)
    const before = signal.windows[signal.windows.indexOf(row) - 1]
    if (before?.loops != null && row.loops !== null && row.landscape_distance !== null) {
      await expect(panel.getByTestId('what-changed')).toContainText(`Loops born by ε${before.loops} → ${row.loops}`)
    }
    const flagged = signal.windows.filter((w) => w.flagged && w.window_end <= row.window_end).at(-1)
    if (flagged) await expect(panel.getByText(`Regime shift ${flagged.window_end}`)).toBeVisible()
    else await expect(panel.getByTestId('no-transition')).toBeVisible()
  })

  await test.step('the Risk Analysis page\'s TDA card shows that score', async () => {
    await main.getByRole('button', { name: 'Back to Risk Analysis', exact: true }).click()
    if (row.shift !== null) await expect(main.getByTestId('tda-score')).toHaveText(String(Math.round(row.shift)))
    else await expect(main.getByTestId('tda-unscored')).toContainText(row.shift_reason ?? '')
  })

  await watch.settled()
  await expect(main.getByText('Loading…')).toHaveCount(0)
  const alerts = main.getByRole('alert')
  expect(await alerts.count(), `the page shows an error: ${(await alerts.allInnerTexts()).join(' | ')}`).toBe(0)
  expect(watch.take(), 'no uncaught error and no 5xx while the page was used').toEqual([])
}
