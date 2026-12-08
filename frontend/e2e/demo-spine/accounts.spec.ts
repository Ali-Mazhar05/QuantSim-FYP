import { expect, test } from '@playwright/test'
import { credentials } from '../dev-smoke/support'
import { apiBase, tokenFor } from '../dev-smoke/spine'

// C-FR-19: the demo accounts exist on TEST with the right roles. seed-test-users creates them
// on every deploy with one shared password (the gate's own, test.admin's); this signs in as
// each and checks what GET /api/platform/auth/me reports, so every TEST deploy proves it.
const ACCOUNTS = [
  ['test.admin', 'admin'],
  ['test.quant', 'quant'],
  ['test.analyst', 'analyst'],
  ['test.viewer', 'viewer'],
] as const

test('each demo account signs in on TEST with its role, active', async ({ request }) => {
  const { password } = credentials()
  const api = await apiBase(request)
  const ranks: number[] = []
  for (const [username, role] of ACCOUNTS) {
    const token = await tokenFor(request, api, username, password)
    const response = await request.get(`${api}/api/platform/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
    expect(response.status(), `GET /auth/me as ${username}`).toBe(200)
    const me = (await response.json()) as { username: string; role: string; status: string; capabilities: string[]; role_rank: number }
    expect(me.username).toBe(username)
    expect(me.role, `${username}'s role`).toBe(role)
    expect(me.status, `${username}'s status`).toBe('active')
    expect(me.capabilities.length, `${username}'s capabilities`).toBeGreaterThan(0)
    ranks.push(me.role_rank)
    // The evidence line in the Jenkins log for the report
    console.log(`C-FR-19 ${username}: role=${me.role} status=${me.status} capabilities=${me.capabilities.join(',')}`)
  }
  // admin > quant > analyst > viewer
  expect(ranks).toEqual([...ranks].sort((a, b) => b - a))
  expect(new Set(ranks).size).toBe(ACCOUNTS.length)
})
