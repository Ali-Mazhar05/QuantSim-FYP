// What the user typed for a run, checked before it is sent. The bounds come from the service
// (GET /api/simulation/limits); until they are read, the contract's fixed bounds apply and the
// service itself refuses a run that is too large for the deployment.

import type { RunLimits } from '../../services/api/simulation'

export const DEFAULT_PATHS = 1000
export const DEFAULT_STEPS = 252

export const HORIZONS = [
  { steps: 21, label: '1 month' },
  { steps: 63, label: '1 quarter' },
  { steps: 252, label: '1 year' },
  { steps: 1260, label: '5 years' },
]

const CONTRACT = { min_paths: 20, max_paths: 100_000, max_steps: 2520 }

export interface RunSizeInput {
  paths: string
  steps: string
  seed: string
}

export interface RunSizeCheck {
  paths: number | null
  steps: number | null
  /** Undefined when left empty (the server draws a seed), null when what was typed is not one. */
  seed: number | undefined | null
  errors: { paths?: string; steps?: string; seed?: string; total?: string }
  /** paths x steps x instruments, when paths and steps are valid. */
  total: number | null
  /** Whether every price will be stored, when the limits are known. */
  storedInFull: boolean | null
  valid: boolean
}

function wholeNumber(text: string): number | null {
  const trimmed = text.trim()
  if (!/^\d+$/.test(trimmed)) return null
  const value = Number(trimmed)
  return Number.isSafeInteger(value) ? value : null
}

export function checkRunSize(input: RunSizeInput, instruments: number, limits: RunLimits | null): RunSizeCheck {
  const bounds = limits ?? CONTRACT
  const errors: RunSizeCheck['errors'] = {}

  let paths = wholeNumber(input.paths)
  if (paths === null || paths < bounds.min_paths || paths > bounds.max_paths) {
    errors.paths = `Paths must be a whole number from ${bounds.min_paths.toLocaleString()} to ${bounds.max_paths.toLocaleString()}.`
    paths = null
  }
  let steps = wholeNumber(input.steps)
  if (steps === null || steps < 1 || steps > bounds.max_steps) {
    errors.steps = `Time steps must be a whole number from 1 to ${bounds.max_steps.toLocaleString()}.`
    steps = null
  }
  let seed: number | undefined | null
  if (input.seed.trim() !== '') {
    seed = wholeNumber(input.seed)
    if (seed === null) errors.seed = `A seed is a whole number from 0 to ${Number.MAX_SAFE_INTEGER}.`
  }

  const total = paths !== null && steps !== null ? paths * steps * Math.max(instruments, 1) : null
  if (limits && total !== null && total > limits.max_run_values) {
    errors.total = `This run needs ${total.toLocaleString()} prices; this server takes at most ${limits.max_run_values.toLocaleString()}. Use fewer paths or time steps.`
  }
  const storedInFull =
    limits && paths !== null && steps !== null
      ? paths * steps <= limits.full_storage_max_values && instruments <= limits.full_storage_max_instruments
      : null

  return { paths, steps, seed, errors, total, storedInFull, valid: Object.keys(errors).length === 0 }
}
