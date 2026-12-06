// Types generated from each service's OpenAPI document (npm run gen:api). Add a service here
// when its schema.d.ts exists; ApiPaths is the intersection of every service's paths that the
// typed helpers accept (`PlatformPaths & MarketPaths & TradingPaths & SimulationPaths & RiskPaths`). Not a
// union: keyof a union keeps only the paths every service has, which is none.
import type { components as MarketComponents, paths as MarketPaths } from './market/schema'
import type { components as PlatformComponents, paths as PlatformPaths } from './platform/schema'
import type { components as RiskComponents, paths as RiskPaths } from './risk/schema'
import type { components as SimulationComponents, paths as SimulationPaths } from './simulation/schema'
import type { components as TradingComponents, paths as TradingPaths } from './trading/schema'

export type {
  MarketComponents,
  MarketPaths,
  PlatformComponents,
  PlatformPaths,
  RiskComponents,
  RiskPaths,
  SimulationComponents,
  SimulationPaths,
  TradingComponents,
  TradingPaths,
}
export type ApiPaths = PlatformPaths & MarketPaths & TradingPaths & SimulationPaths & RiskPaths
