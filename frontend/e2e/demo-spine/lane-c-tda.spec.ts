import { test } from '@playwright/test'
import { laneCTda } from '../dev-smoke/lane-c-tda'

// Lane C's part of the demo spine on TEST (B-FR-21: the spine includes TDA); the steps are in
// dev-smoke/lane-c-tda.ts, shared with the DEV gate
test("the TDA page shows every stage of a real analysis and the API's score", async ({ page, request }) => {
  await laneCTda(page, request)
})
