import { marketHandlers } from './market'
import { riskHandlers } from './risk'
import { simulationHandlers } from './simulation'
import { tradingHandlers } from './trading'

// One file per service: a lane edits its own file and adds one line here.
export { MARKET, RISK, SIMULATION, problem } from './common'

/** The default mock backend. Tests override per case. */
export const handlers = [...marketHandlers, ...simulationHandlers, ...riskHandlers, ...tradingHandlers]
