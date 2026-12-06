import { test } from '@playwright/test'
import { laneCTda } from './lane-c-tda'

// Lane C's step in the DEV gate; the steps are in lane-c-tda.ts, shared with the TEST spine
test("the TDA page shows every stage of a real analysis and the API's score", async ({ page, request }) => {
  await laneCTda(page, request)
})
