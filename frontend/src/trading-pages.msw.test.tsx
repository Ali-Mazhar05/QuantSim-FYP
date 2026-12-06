import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { delay, http, HttpResponse } from 'msw'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { useDemoStore } from './demo/demoState'
import QueryProvider from './hooks/QueryProvider'
import ConfigureStrategy from './pages/trading/ConfigureStrategy'
import CreatePortfolio from './pages/trading/CreatePortfolio'
import Portfolios from './pages/trading/Portfolios'
import Strategies from './pages/trading/Strategies'
import TradeReplay from './pages/trading/TradeReplay'
import { clearSession } from './services/api/client'
import { account } from './test/fakeBackend'
import LocationProbe from './test/LocationProbe'
import { RAN_PORTFOLIO_ID, STRATEGY_ID } from './test/mocks/fixtures/trading'
import { problem } from './test/mocks/handlers'
import { TRADING } from './test/mocks/handlers/trading'
import { server, setupMockServer } from './test/mocks/server'

// A-FR-16, A-NFR-17: each of the five trading pages renders its loading, empty, error (5xx) and
// 403 states on the MSW mock backend (Vitest + MSW). The prototype layout is not changed.
setupMockServer()

const UNKNOWN_ID = '99999999-9999-4999-8999-999999999999'

function renderAt(path: string) {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <QueryProvider>
        <Routes>
          <Route path="/trading/strategies" element={<Strategies />} />
          <Route path="/trading/strategies/new" element={<ConfigureStrategy />} />
          <Route path="/trading/strategies/:id" element={<ConfigureStrategy />} />
          <Route path="/trading/portfolios" element={<Portfolios />} />
          <Route path="/trading/portfolios/new" element={<CreatePortfolio />} />
          <Route path="/trading/replay/:id" element={<TradeReplay />} />
          <Route path="*" element={null} />
        </Routes>
        <LocationProbe />
      </QueryProvider>
    </MemoryRouter>,
  )
}

/** A route that never answers, so the page stays in its loading state. */
function pending(path: string) {
  return http.get(`${TRADING}${path}`, async () => {
    await delay('infinite')
    return HttpResponse.json(null)
  })
}

function answer(path: string, status: number, detail: string) {
  return http.get(`${TRADING}${path}`, () => problem(status, detail))
}

beforeEach(() => {
  clearSession()
  window.localStorage.clear()
  useDemoStore.getState().startSession(account('Quant'))
})
afterEach(() => useDemoStore.getState().logout())

describe('the Strategies page on the mock backend', () => {
  it('shows loading, then the strategies', async () => {
    server.use(
      http.get(`${TRADING}/strategies`, async () => {
        await delay(20)
        return HttpResponse.json([(await import('./test/mocks/fixtures/trading')).strategy])
      }),
    )
    renderAt('/trading/strategies')
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading strategies…')
    expect(within(await screen.findByTestId('strategy-card')).getByText('Momentum 2')).toBeInTheDocument()
    expect(screen.queryByTestId('loading')).toBeNull()
  })

  it('stays in the loading state while the API has not answered', () => {
    server.use(pending('/strategies'))
    renderAt('/trading/strategies')
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading strategies…')
    expect(screen.queryByTestId('strategy-card')).toBeNull()
  })

  it('shows the empty state', async () => {
    server.use(http.get(`${TRADING}/strategies`, () => HttpResponse.json([])))
    renderAt('/trading/strategies')
    expect(await screen.findByText('No strategies yet')).toBeInTheDocument()
  })

  it('shows a 5xx as an error', async () => {
    server.use(answer('/strategies', 500, 'The trading database is unavailable.'))
    renderAt('/trading/strategies')
    expect(await screen.findByRole('alert')).toHaveTextContent('The trading database is unavailable.')
    expect(screen.queryByTestId('forbidden')).toBeNull()
  })

  it('shows a 403 as the forbidden state, not an error', async () => {
    server.use(answer('/strategies', 403, 'Your role may not do this.'))
    renderAt('/trading/strategies')
    expect(await screen.findByTestId('forbidden')).toHaveTextContent('Your role may not do this.')
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('the Configure Strategy page on the mock backend', () => {
  it('shows loading, then the stored strategy in the form', async () => {
    renderAt(`/trading/strategies/${STRATEGY_ID}`)
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading the strategy…')
    expect(await screen.findByRole('heading', { level: 1, name: 'Configure — Momentum 2' })).toBeInTheDocument()
    expect(screen.getByTestId('strategy-name')).toHaveValue('Momentum 2')
    expect(screen.queryByTestId('loading')).toBeNull()
  })

  it('stays in the loading state while the API has not answered', () => {
    server.use(pending('/strategies/:id'))
    renderAt(`/trading/strategies/${STRATEGY_ID}`)
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading the strategy…')
    expect(screen.queryByTestId('strategy-name')).toBeNull()
  })

  it('shows the empty states: a blank form for a new strategy, not found for an unknown one', async () => {
    const blank = renderAt('/trading/strategies/new')
    expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('New Strategy')
    expect(screen.getByTestId('strategy-name')).toHaveValue('')
    expect(screen.queryByTestId('loading')).toBeNull()
    blank.unmount()

    renderAt(`/trading/strategies/${UNKNOWN_ID}`)
    expect(await screen.findByRole('heading', { level: 1, name: 'Strategy not found' })).toBeInTheDocument()
    expect(screen.getByText('No strategy has this id')).toBeInTheDocument()
  })

  it('shows a 5xx on reading the strategy as an error', async () => {
    server.use(answer('/strategies/:id', 503, 'Trading is down for maintenance.'))
    renderAt(`/trading/strategies/${STRATEGY_ID}`)
    expect(await screen.findByRole('alert')).toHaveTextContent('Trading is down for maintenance.')
    expect(screen.queryByTestId('forbidden')).toBeNull()
    expect(screen.queryByTestId('strategy-name')).toBeNull()
  })

  it('shows a 5xx on saving as an error and stays on the form', async () => {
    server.use(http.post(`${TRADING}/strategies`, () => problem(500, 'The strategy could not be stored.')))
    renderAt('/trading/strategies/new')
    fireEvent.change(screen.getByTestId('strategy-name'), { target: { value: 'Rotation' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create Strategy' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The strategy could not be stored.')
    expect(screen.getByTestId('location')).toHaveTextContent('/trading/strategies/new')
    expect(screen.getByTestId('strategy-name')).toHaveValue('Rotation')
  })

  it('shows a 403 as the forbidden state, not an error', async () => {
    server.use(answer('/strategies/:id', 403, 'Not for your role.'))
    renderAt(`/trading/strategies/${STRATEGY_ID}`)
    expect(await screen.findByTestId('forbidden')).toHaveTextContent('Not for your role.')
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('the Portfolios page on the mock backend', () => {
  it('shows loading, then the portfolios with their last run', async () => {
    renderAt('/trading/portfolios')
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading portfolios…')
    const ran = (await screen.findByText('Replay portfolio')).closest('tr') as HTMLElement
    expect(await within(ran).findByText('Succeeded')).toBeInTheDocument()
    const fresh = screen.getByText('Fresh portfolio').closest('tr') as HTMLElement
    expect(await within(fresh).findByText('Not run')).toBeInTheDocument()
  })

  it('stays in the loading state while the API has not answered', () => {
    server.use(pending('/portfolios'))
    renderAt('/trading/portfolios')
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading portfolios…')
  })

  it('shows the empty state', async () => {
    server.use(http.get(`${TRADING}/portfolios`, () => HttpResponse.json([])))
    renderAt('/trading/portfolios')
    expect(await screen.findByText('No portfolios yet')).toBeInTheDocument()
  })

  it('shows a 5xx as an error', async () => {
    server.use(answer('/portfolios', 503, 'Trading is down.'))
    renderAt('/trading/portfolios')
    expect(await screen.findByRole('alert')).toHaveTextContent('Trading is down.')
    expect(screen.queryByTestId('forbidden')).toBeNull()
  })

  it('shows a 403 as the forbidden state, not an error', async () => {
    server.use(answer('/portfolios', 403, 'Refused.'))
    renderAt('/trading/portfolios')
    expect(await screen.findByTestId('forbidden')).toHaveTextContent('Refused.')
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('the Create Portfolio page on the mock backend', () => {
  it('shows loading, then the form with the strategies and environments', async () => {
    renderAt('/trading/portfolios/new')
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading strategies and environments…')
    const picker = await screen.findByTestId('portfolio-environment')
    expect(within(picker).getByRole('option', { name: 'A14 two-symbol fixture (10 sessions)' })).toBeInTheDocument()
  })

  it('stays in the loading state while the API has not answered', () => {
    server.use(pending('/strategies'))
    renderAt('/trading/portfolios/new')
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading strategies and environments…')
    expect(screen.queryByTestId('portfolio-environment')).toBeNull()
  })

  it('shows the empty state when there is no strategy to build on', async () => {
    server.use(http.get(`${TRADING}/strategies`, () => HttpResponse.json([])))
    renderAt('/trading/portfolios/new')
    expect(await screen.findByText('No strategies yet')).toBeInTheDocument()
    expect(screen.queryByTestId('portfolio-environment')).toBeNull()
  })

  it('shows a 5xx as an error', async () => {
    server.use(answer('/strategies', 500, 'Broken.'))
    renderAt('/trading/portfolios/new')
    expect(await screen.findByRole('alert')).toHaveTextContent('Broken.')
    expect(screen.queryByTestId('forbidden')).toBeNull()
  })

  it('shows a 403 as the forbidden state, not an error', async () => {
    server.use(answer('/strategies', 403, 'Refused.'))
    renderAt('/trading/portfolios/new')
    expect(await screen.findByTestId('forbidden')).toHaveTextContent('Refused.')
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('the Trade Replay page on the mock backend', () => {
  it('shows loading, then the stored log ready to play', async () => {
    renderAt(`/trading/replay/${RAN_PORTFOLIO_ID}`)
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading the trade log…')
    // The controls show 0 / 0 while the log loads, so wait for the count, not the element
    await waitFor(() => expect(screen.getByTestId('replay-position')).toHaveTextContent('0 / 7'))
    expect(screen.getByTestId('replay-status')).toHaveAttribute('data-status', 'Ready')
  })

  it('stays in the loading state while the API has not answered', () => {
    server.use(pending('/portfolios/:id'))
    renderAt(`/trading/replay/${RAN_PORTFOLIO_ID}`)
    expect(screen.getByTestId('loading')).toHaveTextContent('Loading the trade log…')
    expect(screen.getByTestId('replay-play')).toBeDisabled()
  })

  it('shows the empty state for a portfolio that has not run', async () => {
    server.use(
      http.get(`${TRADING}/portfolios/:id/events`, () => HttpResponse.json({ items: [], next_cursor: null })),
    )
    renderAt(`/trading/replay/${RAN_PORTFOLIO_ID}`)
    expect(await screen.findByText('This portfolio has not run yet')).toBeInTheDocument()
  })

  it('shows a 5xx as an error', async () => {
    server.use(answer('/portfolios/:id/events', 500, 'Log unavailable.'))
    renderAt(`/trading/replay/${RAN_PORTFOLIO_ID}`)
    expect(await screen.findByRole('alert')).toHaveTextContent('Log unavailable.')
    expect(screen.queryByTestId('forbidden')).toBeNull()
  })

  it('shows a 403 as the forbidden state, not an error', async () => {
    server.use(answer('/portfolios/:id', 403, 'Refused.'))
    renderAt(`/trading/replay/${RAN_PORTFOLIO_ID}`)
    expect(await screen.findByTestId('forbidden')).toHaveTextContent('Refused.')
    expect(screen.queryByRole('alert')).toBeNull()
  })
})
