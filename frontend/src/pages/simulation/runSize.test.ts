import { describe, expect, it } from 'vitest'
import { runLimits } from '../../test/mocks/fixtures/simulation'
import { checkRunSize, type RunSizeInput } from './runSize'

const input = (over: Partial<RunSizeInput> = {}): RunSizeInput => ({ paths: '1000', steps: '252', seed: '', ...over })

describe('checkRunSize', () => {
  it('accepts the demo run and stores it in full', () => {
    const check = checkRunSize(input(), 5, runLimits)
    expect(check).toMatchObject({ valid: true, paths: 1000, steps: 252, total: 1_260_000, storedInFull: true })
    expect(check.seed).toBeUndefined()
  })

  it.each(['', '19', '100001', '1.5', '-5', 'many', '1e3'])('refuses %j paths', (paths) => {
    const check = checkRunSize(input({ paths }), 2, runLimits)
    expect(check.valid).toBe(false)
    expect(check.errors.paths).toMatch(/from 20 to 100,000/)
  })

  it.each(['', '0', '2521', '2.5'])('refuses %j time steps', (steps) => {
    expect(checkRunSize(input({ steps }), 2, runLimits).errors.steps).toMatch(/from 1 to 2,520/)
  })

  it('takes the edges of every range', () => {
    expect(checkRunSize(input({ paths: '20', steps: '1' }), 1, runLimits).valid).toBe(true)
    expect(checkRunSize(input({ paths: '100000', steps: '200' }), 1, runLimits).valid).toBe(true)
    expect(checkRunSize(input({ steps: '2520' }), 1, runLimits).valid).toBe(true)
  })

  it('refuses a run larger than this server generates, counting every instrument', () => {
    expect(checkRunSize(input({ paths: '10000' }), 5, runLimits).valid).toBe(true) // 12.6 million
    const check = checkRunSize(input({ paths: '10000' }), 10, runLimits) // 25.2 million
    expect(check.valid).toBe(false)
    expect(check.errors.total).toMatch(/25,200,000 prices.*at most 20,000,000/)
  })

  it('says when paths will not be stored: too many values per instrument, or too many instruments', () => {
    expect(checkRunSize(input({ paths: '1001' }), 5, runLimits).storedInFull).toBe(false)
    expect(checkRunSize(input({ paths: '100', steps: '21' }), 11, runLimits).storedInFull).toBe(false)
    expect(checkRunSize(input(), 10, runLimits).storedInFull).toBe(true)
  })

  it('keeps a typed seed and refuses one a browser cannot hold exactly', () => {
    expect(checkRunSize(input({ seed: ' 42 ' }), 1, runLimits).seed).toBe(42)
    expect(checkRunSize(input({ seed: '0' }), 1, runLimits).seed).toBe(0)
    expect(checkRunSize(input({ seed: String(Number.MAX_SAFE_INTEGER) }), 1, runLimits).valid).toBe(true)
    expect(checkRunSize(input({ seed: '9007199254740993' }), 1, runLimits).errors.seed).toBeDefined()
    expect(checkRunSize(input({ seed: 'abc' }), 1, runLimits).valid).toBe(false)
  })

  it('without the limits applies the fixed bounds and leaves the size to the service', () => {
    const check = checkRunSize(input({ paths: '100000', steps: '2520' }), 40, null)
    expect(check.valid).toBe(true)
    expect(check.storedInFull).toBeNull()
    expect(checkRunSize(input({ paths: '19' }), 1, null).valid).toBe(false)
  })
})
