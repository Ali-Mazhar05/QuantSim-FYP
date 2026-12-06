# Lane C completion brief

For: Ali (review, TEST promotion, release) and Afnan (audit). From: Hamza. Date: 5 Dec 2026.

Lane C (TDA, the risk service and the statistics) is built, merged into `develop` and verified end
to end on DEV. I am moving to the final report. This brief covers:

- what Lane C delivered and where each part lives;
- the review of the whole lane against the handoff plan, with its findings and how they were fixed;
- what is still open, by owner;
- whether Iteration 2 is complete;
- how to change anything in Lane C if your audit or review needs it.

---

## 1. Summary

| Question | Answer |
|---|---|
| Is Lane C's code finished? | Yes. Every task in the plan (0 to 16) is merged. Two last Lane C PRs (section 4) add the review's fixes and the evidence that has arrived |
| Does it work end to end? | Yes, on DEV: `develop` build 156 (`0ffafb9`, with the review's fixes) passed every deploy step, including the risk live check and the Playwright TDA step, and set `quantsim/dev-verified`. Risk reports content hash `db9f38d08846` |
| Is it on TEST? | No. TEST was last promoted on 25 Nov (#222), and 59 commits on `develop` are not on TEST. That includes all of Lane C |
| Is Iteration 2 complete? | **Not yet.** The build is complete on DEV for Lane C. TEST, the TEST evidence, the report gaps, Lane A's open work and the `v0.2.0` release remain (section 3) |
| What does Afnan do? | The audit in section 5, plus his own items in section 3 |
| What does Ali do? | The review and TEST promotion in section 6, the TEST evidence, and the release |

---

## 2. What Lane C delivered

### 2.1 Pull requests

Each task went through `feature/*` into `lane/c-quant`, then through `lane/c-quant` into `develop`. The `develop` build after each one passed DEV verification.

| Task | What | PRs (feature, lane) | DEV build |
|---|---|---|---|
| 0 | `develop` brought into the lane | #228 | n/a |
| 1 | ADR 07 (TDA basket and score), ADR 10 (scope cut), the ADR 06 amendment, the chapter outline | #229 | n/a |
| 2 | The risk image with the TDA library (giotto-ph) | #231, #232 | 139 |
| 3 | The TDA maths core: distance, persistence, Betti curves, landscapes, score, transitions | #233, #234 | 140 |
| 4 | `risk_db`: schema, migration, ERD, named constraints, hypertable | #235, #236 | 141 |
| 5 | DEV data coverage report: 40 of 40 names at 100% | #238, #239 | 144 |
| 6 | The TDA job (K1 `tda.analysis`) and `POST /api/risk/tda/analyses` | #240, #241 | 145 |
| 7 | The read API and the role matrix | #242, #243 | 146 |
| 8 | Transitions and the two event contracts | #244, #245 | 147 |
| 10 | The risk live check on every DEV deploy | #246, #247 | 148 |
| 11 | The TDA Analysis page on the risk API | #248, #249 | 149 |
| 11b | The TDA step in the DEV Playwright gate | #250, #251 | 150, 151 |
| 12 | The validation study (C16) | #252, #253 | 152 |
| 13 | The C22 planted-fault dataset and comparison | #254, #255 | 153 |
| 14 | The performance study (C23) | #256, #257 | 154 |
| 15, 16 | The Lane C chapter and the report assembly | #258, #259 | 155 |
| Review | The review's fixes: changed or empty input fails with a reason; ADR 07 amended (section 4.1) | #262, #263 | 156 |

The plan has no task 9.

### 2.2 Where everything lives

| Area | Path |
|---|---|
| TDA maths (pure functions, no I/O) | `services/risk/src/qs_risk/domain/tda/`: `distance.py`, `persistence.py`, `betti.py`, `landscape.py`, `score.py`, `transition.py`. `__init__.py` holds `GRID` and `TDA_CODE_VERSION` |
| The job | `services/risk/src/qs_risk/tda_job.py`: fetch, then one transaction per window, resume, failures (ADR 07 D10) |
| Correlation input | `services/risk/src/qs_risk/ports.py` (the port). Adapters in `adapters/`: `market_correlations.py` (C4 in chunks, ADR 07 D2) and `file_correlations.py` (tests and offline) |
| Wiring | `composition.py`: the file adapter wins if `QS_RISK_CORRELATION_FILE` is set, then the market if `QS_RISK_MARKET_URL` is set. With neither, POST answers 503 |
| API | `api_tda.py` (POST and its validation), `reads.py`, `schemas.py`, `paging.py`, `analyses.py` (marks failed analyses on read) |
| Database | `models.py`, `migrations/versions/0002_tda.py`. The ERD is in `docs/diagrams/risk_db.md`, from `services/risk/scripts/erd.py` |
| Events | `contracts/events/risk.tda.completed.v1.schema.json`, `risk.regime.transition.v1.schema.json`. Samples are in `contracts/events/samples/risk/`. Topic `quantsim.risk.tda_analysis` |
| Page | `frontend/src/pages/tda/`: `TdaAnalysis.tsx`, `TdaStartForm.tsx`, `TdaPipelineNav.tsx`, `tdaStates.tsx`, `TdaAnalysis.test.tsx`. The hooks are in `frontend/src/hooks/useTda.ts`, the API calls in `frontend/src/services/api/risk.ts`, and the generated client in `frontend/src/services/generated/risk/` |
| DEV gate step | `frontend/e2e/dev-smoke/lane-c-tda.spec.ts` |
| Live check | `ci/scripts/risk-live-check.sh` (DEV only) and `ci/scripts/risk_live_check.py` (`--self-test` runs its own 25 examples) |
| Studies | `services/risk/studies/`: `coverage_report.py`, `tda_validation.py`, `fetch_validation_inputs.py`, `performance.py`, `c22/`. Data in `studies/data/` |
| Decisions | `docs/adr/0007-tda-basket-and-score.md` (D1 to D10), `0010-scope-cut.md`, the amendment paragraph in `0006-prototype-ui-additions-only.md` |
| Report | `docs/report/lane-c.md` (chapter), `iteration2-report.md` (assembly), `tda-validation.md`, `performance.md`, `data-coverage-dev.md`, `figures/`. Diagrams in `docs/diagrams/engine-sequence.md` and `job-states.md` |

### 2.3 The API

All routes are under `/api/risk/tda`:
- **Reading** needs any signed-in role.
- **Starting** needs `run_tda`: analyst, quant and admin. A viewer gets 403.

| Method and path | What |
|---|---|
| `POST /analyses` | Start an analysis: 8 to 40 instruments, start, end, `window_length` (default 60), `step` (default 5), and an `Idempotency-Key` header. Answers 202. The same key returns the first answer |
| `GET /analyses` | List, paged |
| `GET /analyses/{id}` | Status, `windows_total`, `windows_done`, `counts` (windows, skipped, flagged), versions, `failure_reason` |
| `GET /analyses/{id}/windows` | Windows, paged (the page asks for 1000 at a time) |
| `GET /analyses/{id}/windows/{wid}/distance`, `/diagram`, `/betti`, `/landscape` | The stored artifacts. A skipped window answers 409 |
| `GET /analyses/{id}/scores` | Score per window: 0 to 100, or null with a reason |
| `GET /analyses/{id}/transitions` | Landscape distance, threshold and flag per window |

---

## 3. Is Iteration 2 complete?

**Not yet.** Lane C's build is complete and verified on DEV. Iteration 2 ends with the `v0.2.0` release: Lane A's chapter holds A-FR-22 for the 23 Dec release. These items are left:

| # | Item | Owner | Blocks |
|---|---|---|---|
| 1 | Merge the last two Lane C PRs (section 4) into `develop`; the build must reach `dev-verified` | Hamza (Ali reviews) | TEST promotion of the final Lane C |
| 2 | Lane A: #260 (ensemble backtest) and #261 (paced runs, A20) are merged into `lane/a-trading` but not yet into `develop`. Bring them in, and update `lane-a.md` if they change its rows | Ali | promotion, if they are in scope |
| 3 | Lane B: `lane-b.md` B-FR-21 still says the TEST spine was not run, while `lane-a.md` records it passing on TEST build 39. Confirm the chapter is final | Afnan | report |
| 4 | `docs/adr/README.md` lists ADRs 01, 02, 03, 06 and 08 as Proposed, but each record says Accepted | Afnan | report |
| 5 | Promote `develop` to `test`; the TEST build must reach `quantsim/test-verified` | Ali | everything on TEST |
| 6 | TEST data: backfill the 40 names, then `coverage_report.py --env test`, giving `docs/report/data-coverage-test.md` (C-FR-18) | Ali | C-FR-18 |
| 7 | C22: run on DEV (gives `expected-report.json`), then on TEST (run id, date, "0 differences") (C-FR-20). Afnan approves each run | Ali, Afnan | C-FR-20 |
| 8 | Sign in as each `test.*` account on TEST and record the role and capabilities from `GET /api/platform/auth/me` (C-FR-19) | Ali | C-FR-19 |
| 9 | The lab PC's CPU, cores, RAM and OS for the performance host line (C-FR-21) | Ali | C-FR-21 |
| 10 | Report gaps: the faculty template and PDF method, both chapters confirmed final, the review of the two diagrams, the disclosures, Afnan's Tables 12 and 25 rows (section 7). Also refresh Ali's and Afnan's rows of the contribution table in `iteration2-report.md` section 8: they predate #260 and #261, while Hamza's row is counted to #262 | Ali, Afnan | C-FR-22, the report |
| 11 | Bump `VERSION` from 0.1.7 to 0.2.0 by a feature PR into `develop`, then promote TEST to acceptance (sign-off), then acceptance to `main` (tag `v0.2.0`) | Ali | the release |
| 12 | Demo practice: the refused basket of 7, the 40-name analysis, and the honest line about Feb to Mar 2020 (section 9) | all | the demo |

After item 1, the requirement totals for Lane C will be:
- **C-FR:** 18 implemented and 4 partial. C-FR-19 is proved by the TEST gate on every deploy (#274, build 44). The partial rows are C-FR-18, 20 and 21, which wait on Ali's TEST evidence and host line, and C-FR-22, which waits on the report gaps.
- **C-NFR:** 15 implemented and 0 partial. The page screenshot completes C-NFR-15.

---

## 4. The last two Lane C pull requests

> **State:**
> - The fixes are **#262**, merged into `lane/c-quant`, and lane PR **#263** brought them into `develop`. Build 156 is dev-verified, and risk's hash is `db9f38d08846`.
> - The evidence PR follows, by the same route.
>
> Both use merge commits.

### 4.1 The review's fixes (#262, `feature/c-tda-hardening`; lane PR #263)

This PR changes the risk image, so DEV redeploys and the live check runs again.

| Finding | Fix | Test (in `services/risk/tests/test_tda_job.py`) |
|---|---|---|
| 1. A resumed analysis did not check that the windows fetched again matched those already stored, so a change in market data between two attempts could mix two versions of the data in one analysis | `_check_unchanged` compares each stored window's dates and C4 fingerprint with the fetched window at the same position. On a mismatch the analysis fails for good with "the market's correlations changed after N windows were stored (window K differs); start a new analysis". This is checked inside the transaction, so nothing is updated | `test_a_resume_after_the_market_data_changed_fails_instead_of_mixing_two_versions` |
| 2. A range shorter than one window "succeeded" with 0 windows, and the page showed nothing | The job fails the analysis with "no correlation windows: the range holds fewer than N sessions the instruments share". This applies to both adapters | `test_a_range_shorter_than_one_window_fails_the_analysis_with_a_reason` |
| 3. No test covered an error that isn't a market error on the last attempt | New test: three attempts each raising, then "failed after 3 attempts: RuntimeError: ..." | `test_an_unexpected_error_on_every_attempt_fails_the_analysis_with_its_type` |
| 4. ADR 07 D6 did not state the score's two-value minimum history (`max(2, min(30, M))`) | "Amendment (Lane C), 2026-12-05" paragraphs in ADR 07 D6 and D10 | n/a |

The 60/5 analyses that run today are unaffected, and so are the maths, the schema and the API shape.

### 4.2 The evidence and the chapter (`feature/c-report-evidence`)

This is documentation only, so no image hash changes. It fills these gaps:

| Gap | Evidence | Where it goes |
|---|---|---|
| C-FR-07: windows and skipped counts from a live-check evidence line | Build 155, 10:27:11Z: `evidence: analysis 8c3e1c99-0553-4ebd-8699-051c98acd715, windows 62, skipped 0, last score 43.80421000005728, p95 artifact 2 ms, scores 2 ms, submit 5 ms (C-NFR-06)` | `lane-c.md` C-FR-07 row |
| C-NFR-15: the page screenshot beside the prototype's | DEV, the Returns stage of an 8-name analysis (requested range 2026-05-28 to 2026-11-16, window 12). It pairs with `docs/presentation/screenshots/28-flow-13-tda-returns.png` | `docs/report/figures/`, and the C-NFR-15 row becomes Implemented |
| The 40-name analysis counts (task 6) | Analysis `9a69e8e4-20d9-443b-94c5-d09ff2539b7d`: succeeded, 566 windows, 0 skipped, 50 flagged, created 09:10:52Z and finished 09:11:05Z (12.4 s) | C-FR-12 row and the validation section |
| Section 15: Hamza's tool use disclosure | Hamza's final text | `lane-c.md` section 15, and the Lane C line in `iteration2-report.md` section 7 |
| The review's fixes | The PR in 4.1 | C-NFR-11 row (new test names), the test counts in section 8, and a line on the `score IS NOT NULL` check |

After it, the gaps left are Ali's and Afnan's (section 7).

---

## 5. For Afnan: the audit

### 5.1 What was already checked

The whole lane was reviewed against the handoff plan (file 04), the task prompts (file 05, using the review template at its end) and the requirement-to-proof map (file 06):

| Check | Result |
|---|---|
| Every acceptance criterion has its test | Every test name given in files 04, 05 and 06 exists in the code |
| Edits outside the allowed files | None. The 17 files outside Lane C's folders were each changed only by the task that names them, and only within scope. Nothing changed in `deploy/`, the Jenkinsfile, other services, `libs/qs_quant` or the shared sample folders |
| Maths against ADR 07 D3 to D7 | Matches line by line, and so do the chunking (D2) and the failure handling (D10). The chunk restart is exact on the real C4, which builds its window grid from the range's start over stored per-session returns |
| Deliberate differences from the spec | (a) The score check adds `score IS NOT NULL`: as written, the database would have accepted a row with neither a score nor a reason. (b) The score needs at least two earlier values; this only matters at a step of 252 or more. Both are recorded |
| Tests that would still pass if their requirement broke | None found among the job, chunking, role matrix, reads, events and page-state tests. They assert stored and returned values, and the role test fixes the exact set of routes |
| Warning filters, type ignores, skips | One warning filter (persim's `SyntaxWarning`, limited to persim's files). No `type: ignore`. Two skips by design: the database tests without a database, and the C22 expected-report test until `expected-report.json` exists |
| Findings | The three faults and one nit in section 4.1 |

### 5.2 Results to reproduce

Local runs on `develop` `a1ba7a6`, with `CI_CACHE_VOLUME=qs-ci-cache-laptop`:

| Check | Command | Result |
|---|---|---|
| Risk CI | `ci/scripts/python-ci.sh services/risk` | ruff, format and mypy clean. 193 passed, 1 skipped. `domain/` coverage 100% (gate 95%) |
| Risk migrations | `ci/scripts/migration-check.sh risk` | passed |
| `qs_quant` | `ci/scripts/python-ci.sh libs/qs_quant` | 113 passed |
| Frontend | `ci/scripts/frontend-ci.sh` | Lint and typecheck clean. Every test that started passed, including the 13 TDA page tests. In three laptop runs, 15 to 19 of the 24 test files timed out starting their Vitest workers, a different set each time; Lane A's #261 reports the same. Jenkins runs the full suite, green on build 155 |
| Live check self-test | `python ci/scripts/risk_live_check.py --self-test` | 25 of 25 |

With #262, risk CI reports 196 passed and 1 skipped (preflight of #262), and coverage stays at 100%.

### 5.3 What to audit

1. **The fixes PR (#262, section 4.1).** Read `tda_job.py` (`StoredWindowsChanged`, `_check_unchanged`, the empty-windows branch in `handle`) and the three new tests. Check the ADR 07 amendments against the code.
2. **The shared files you own.** GitHub shows no approval on these PRs:
   - #248: `frontend/src/demo/permissions.ts` (one line, letting a viewer open the TDA page), the routes, and `package.json` (only its `gen:api` line).
   - #229: the ADR 06 amendment. The page uses exactly the four additions it allows: the analysis picker, the window picker, the start form and the threshold slider.
3. **The page against ADR 06 and file 07.**
   - Stored rows only, with nothing computed in the browser apart from display scaling ("Scaled for display").
   - Viewers see no start form.
   - Every state is tested: loading, empty (with and without `run_tda`), running, failed, data, skipped window, error and 403.
4. **The C4 contract test.** `services/risk/tests/contract/test_c4_contract.py` checks every field risk reads from the market's correlation API against the market's published OpenAPI document (`frontend/src/services/generated/market/openapi.json`). Jenkins checks every project on every pull request, so a market change that renames or retypes one of those fields fails in the market's own PR.
5. **Your own items in section 3:** 3, 4, 7 (approve the C22 runs) and 10 (your disclosure and your Tables 12 and 25 rows).

### 5.4 UI connectivity and mock data (Afnan's request)

Checked on `develop` at `0ffafb9`, 5 Dec 2026. Every routed page, the top bar and every service's source were checked for where their data comes from.

**Lane C on the UI is connected end to end.** Everything the TDA Analysis page (`/risk/tda-analysis`) shows comes from the risk API:
- the analysis picker lists `GET /analyses`;
- the window picker pages through `/windows`;
- each of the seven stages draws its stored artifact (`/distance`, `/diagram`, `/betti`, `/landscape`);
- the signal stage reads `/scores` and `/transitions`;
- "New Analysis" posts `POST /analyses` with an idempotency key and follows the job until it ends.

The DEV gate's `lane-c-tda.spec.ts` proves this on every `develop` deploy. It signs in on the website, opens a real analysis, steps through all seven stages, checks each chart against what the API stored, and checks that the score shown equals the API's. `lane-c.md` section 5 has a screenshot.

The page has one link to the prototype's demo state. Stepping through its stages marks the "TDA module" as run in the demo flow (`startRiskModule`/`completeRiskModule`). That unlocks the mock risk pages below, and the "Next" button names the next mock module. As a result Risk Overview then shows the **fixed TDA score of 84**, which is not the real score. ADR 10 records this as "two TDA scores".

**Backend: nothing is stubbed.** No service's `src/` has a dummy, fake, stub or placeholder. The only `NotImplementedError`s are:
- three abstract methods of a base class in `qs_trading/adapters/http_environment.py`;
- Windows-only signal handling in each `cli.py`.

The services call each other for real:
- trading reads `http://market:8000` and `http://simulation:8000`;
- simulation and risk read `http://market:8000`;
- each uses its service token (ADR 09).

The market uses Tiingo prices on DEV, TEST, acceptance and production; the fixture vendor is only the compose default. Two things for Ali to note:
- On DEV only, trading also offers a bundled demo environment (`TRADING_DEMO_ENVIRONMENTS=bundled`) for the trading live check. It is refused outside local and DEV. The comment above it in `deploy/env/dev.env` ("until the market adapters exist") is out of date.
- Risk and simulation reach the market only when their client secret is in that environment's secrets. Risk's `QS_RISK_MARKET_URL` defaults to the market only if `RISK_SERVICE_CLIENT_SECRET` is set. Without it, risk's `/health` is fine but `POST /analyses` answers 503. So check `RISK_SERVICE_CLIENT_SECRET` in TEST's, acceptance's and production's secrets before the demo.

**Frontend pages on real APIs:**
- sign-in, sign-up and the password pages;
- market environments, market data, instruments and replay;
- every simulation page, including the fan chart from stored quantiles;
- trading strategies, portfolios and trade replay;
- TDA Analysis;
- the audit log;
- users;
- system health;
- the Security tab of Settings.

The chart components still contain a generator, but on these pages it is only a fallback: each page passes the stored data.

**Frontend pages and parts still on fixed data:** all of these are ADR 10's record, and they belong to later iterations: stress and ML in Iteration 3, explanations, the dashboard and alerts in Iteration 4.

| Where | Shows | Labelled as mock? | Owner |
|---|---|---|---|
| Dashboard | A fixed portfolio, generated equity and drawdown curves, mock risk and alerts | No | Lane B (frontend) |
| Risk Overview, Composite, Stress Testing, Attribution | Fixed scores, losses and drivers. Risk Overview's TDA score is the fixed 84 | No | Lane B (frontend); the TDA score link is Lane C |
| Explanations, News Extraction | Fixed text and headlines | Yes | n/a |
| Alerts, Reports, ML Models, Predictions, Features | Fixed lists, forecasts and features | No | Lane B (frontend) |
| Settings (except Security), Architecture | Fixed values | No | Lane B (frontend) |
| Roles | The role matrix from `demo/permissions.ts`, which mirrors the backend's `ROLE_CAPABILITIES`. It is a static copy, not mock data | n/a | n/a |
| Top bar: System Activity panel | A fixed event list | Yes ("Illustrative event stream") | n/a |
| Top bar: alerts | The same mock alerts as the Alerts page | No | Lane B (frontend) |
| **Top bar: "Simulation Idle / Running / Ready"** | **The prototype's demo flow state, not real runs.** No simulation page updates it, so it says "Idle" even while a real Monte Carlo run is going. **ADR 10 does not list this** | No | Lane B (frontend) |

**Recommended, in order of effect for the demo.** These are all frontend shared files owned by Lane B, so each is Afnan's change or needs his approval:
1. A "Mock data, built in Iteration 3/4" banner on every unlabelled page above. ADR 10 already names this as the follow-up.
2. Drive the top bar's simulation chip from the real simulation runs (for example the latest run's status from the simulation API), or remove it. Add it to ADR 10's record either way.
3. Optional and larger: show the latest real TDA score on Risk Overview in place of the fixed 84. That would be a Lane C change plus an ADR 10 amendment. Until then, the demo says that only the TDA Analysis page's score is real.

---

## 6. For Ali: review, TEST promotion and the TEST evidence

### 6.1 Before promoting

1. Review and merge the two PRs in section 4, through `lane/c-quant` into `develop`, with merge commits.
2. Wait for the `develop` build to reach `quantsim/dev-verified`. Then check that risk's `/health` reports the new content hash. For #262 and #263 this is done: build 156, `db9f38d08846`.
3. Decide whether Lane A's #260 and #261, now in `lane/a-trading`, should go into the same promotion.
4. Review the shared files you own. GitHub shows no approval on these PRs:
   - #231: `uv.lock`.
   - #242: `scripts/export-openapi.py`.
   - #246: the live check.
   - #250: the gate spec.
5. Check that risk events reach Redpanda on DEV. The relay runs inside the risk API container on DEV (`EMBEDDED_WORKERS=true`), and no Lane C test uses a real broker. In the DEV risk database, run this; `written` should equal `published`:
   ```sql
   SELECT event_type, count(*) AS written, count(published_at) AS published FROM outbox GROUP BY event_type;
   ```
   Or run `rpk topic describe quantsim.risk.tda_analysis` in `qs-dev-redpanda-1`.

### 6.2 Promotion

`scripts/pr.sh promote develop test`, then merge with a merge commit once the Jenkins check and `quantsim/dev-verified` are green.

**What TEST checks for Lane C:**
- The TEST deploy runs the smoke test and the `demo-spine` Playwright gate (Lanes A and B).
- It does **not** run the risk live check (DEV only, because it writes analyses) or the TDA gate step (in `dev-smoke` only).
- So after the deploy:
  - Check that risk's `/health` and `/ready` on TEST answer.
  - Check that TEST's risk has `QS_RISK_MARKET_URL` set. Without it, POST answers 503.
  - Once the 40 names are backfilled, open the TDA page on TEST and run one analysis.

### 6.3 The TEST evidence

**C-FR-18, TEST coverage.**
1. Backfill the 40 names on TEST.
2. From `services/risk`, with `QS_USERNAME` and `QS_PASSWORD` exported as in Appendix A step 0, run:
   ```bash
   uv run --frozen python studies/coverage_report.py --env test --base-url "$API" --universe ../../contracts/universes/tda-40.json
   ```
   `$API` is TEST's `apiBaseUrl`.
3. Commit the `docs/report/data-coverage-test.md` it writes.

Every name must be at 98% or more. For names that fail, the script prints the backfill requests to start; it never sends them.

**C-FR-19, accounts.** Sign in as `test.admin`, `test.quant`, `test.analyst` and `test.viewer` on TEST, and record each one's role and capabilities from `GET /api/platform/auth/me`.

My copy of the `test.*` password is refused on DEV, though the DEV checks sign in fine with the one in the secrets. Please send me the current password by your usual private channel; I need it for the demo.

**C-FR-20, C22.**
- Run on DEV first, with `--write-expected`. Commit the `contracts/fixtures/c22/expected-report.json` it writes. That un-skips `test_c22_dataset.py`'s expected-report test.
- After promotion, run on TEST without that flag. Record the run id, the date and the "0 differences" line.
- Afnan approves each run.
- The commands are in Appendix A.

**C-FR-21, host line.** With the lab PC's specification, from `services/risk`, run:
```bash
uv run --frozen python -m studies.performance --render-only --build 153 --cpu "<model>" --cores <n> --ram "<GB>" --os "<name and version>"
```
It rewrites the host line in `docs/report/performance.md` from the stored samples in `studies/data/`, with no new measurement. Copy the line into `lane-c.md` section 11.

---

## 7. Report gaps left after section 4

The no-placeholder check is `grep -n -E "TODO|TBD|lorem|XX|<needs:" docs/report/*.md`.

| Gap | File | Owner |
|---|---|---|
| `data-coverage-test.md` (C-FR-18, section 10) | `lane-c.md` | Ali |
| `expected-report.json` from DEV (C-FR-20, section 10) | `lane-c.md` | Ali |
| The TEST C22 run id, date and "0 differences" (C-FR-20, section 10) | `lane-c.md` | Ali |
| The lab PC's specification (C-FR-21, section 11) | `lane-c.md`, `performance.md` | Ali |
| The faculty template and the PDF method | `iteration2-report.md` | Ali |
| `lane-a.md` is final | `iteration2-report.md` | Ali |
| Review of `engine-sequence.md` and `job-states.md` against the code | `iteration2-report.md` | Ali |
| Ali's disclosure | `iteration2-report.md` (and `lane-a.md` section 8) | Ali |
| `lane-b.md` is final | `iteration2-report.md` | Afnan |
| Afnan's disclosure | `iteration2-report.md` (and a section in `lane-b.md`) | Afnan |
| Afnan's rows for Tables 12 and 25 | `iteration2-report.md` | Afnan |

When you fill a gap:
1. Replace its `<needs: ...>` with the evidence.
2. Remove its line from the "Gaps to fill" list at the end of the same file.
3. If it changes a row's status, update the totals in `lane-c.md` section 7 and in `iteration2-report.md` section 1. The partial lists below that table change too.

**With the last gap,** delete the whole "Gaps to fill" section of both `lane-c.md` and `iteration2-report.md`. The report's gap section quotes the grep pattern, so it matches the check itself.

**After the faculty template arrives,** reorder `iteration2-report.md` to it. It currently follows the C18 item order and links the three chapters rather than copying them.

---

## 8. How to change Lane C

These are the rules the lane followed, to keep the evidence valid:

| If you change | Also do | Check with |
|---|---|---|
| A formula in `domain/tda/` | Raise `TDA_CODE_VERSION` in `domain/tda/__init__.py`, so stored analyses show which code made them (ADR 07 D9). Add an "Amendment" paragraph to ADR 07 | `python-ci.sh services/risk`: tests in `tests/tda/`, and the 95% `domain/` coverage gate |
| The schema | Add a new migration; never edit `0002_tda.py`, which is deployed. Regenerate the ERD with `services/risk/scripts/erd.py` | `migration-check.sh risk`, `tests/test_erd.py`, `tests/test_schema.py` |
| A route or response | Export the OpenAPI with `scripts/export-openapi.py`, then run `npm run gen:api` in `frontend/` | `tests/test_openapi_export.py`, the frontend typecheck |
| An event's payload | Add a new schema version in `contracts/events/` and its sample in `contracts/events/samples/risk/`. Never put risk samples in the shared `samples/valid` or `samples/invalid` folders | `tests/test_events.py` |
| The page | Keep to the ADR 06 amendment's four additions, and update `TdaAnalysis.test.tsx` | `frontend-ci.sh`; the DEV gate step in `lane-c-tda.spec.ts` runs on the next `develop` build |
| The basket limit (40) | C4's limit, the API check, a migration of `tda_analysis_basket_size`, and ADR 07 | n/a |
| The job's failure handling | Keep ADR 07 D10 and its amendment in step | `tests/test_tda_job.py` |

Other rules:
- The risk image hash covers `services/risk` and the libraries it uses. `docs/` is outside every image hash, so a documentation PR rebuilds nothing.
- The risk live check fails the DEV deploy if a p95 is over its limit (C-NFR-06), so a slow change shows up there first.
- Commit style: "addition to <area>: <what>", 10 words or fewer. Merge commits only. No merge while Jenkins is red.

---

## 9. Results to know for the demo and the viva

| Item | Value | Source |
|---|---|---|
| 40-name analysis on DEV | 566 windows, 0 skipped, 50 flagged, 12.4 s submit to succeeded | analysis `9a69e8e4-...` |
| Performance (C-NFR-05) | p50 13.3 s, p95 14.4 s for 40 names and 566 windows (n = 10, build 153); target 5 min | `performance.md` |
| Read latency (C-NFR-06) | submit p95 71 ms, artifacts p95 307 ms, scores p95 230 ms (n = 30 each) | `performance.md` |
| Validation (C16) | Null models p = 0.010 (the smallest possible with 200 permutations). A basket bootstrap moves the score by a median band of 36.8 points. The score is descriptive, not predictive | `tda-validation.md` |
| Feb to Mar 2020 | **No window flagged.** All 8 windows were scored, around the 34th percentile. Two windows ending 2020-01-06 and 2020-01-13 are flagged. At about one flag in 11 windows, that is not evidence of an early warning, so do not present it as one | the 40-name analysis; `tda-validation.md` |
| 2022 | Two windows flagged, ending 2022-10-07 and 2022-10-14 | the same |
| Refused basket of 7 | The API answers 422. The database refuses it as well, naming `tda_analysis_basket_size` | `tests/test_schema.py` |

Known limits are in `lane-c.md` section 13:
- the score is descriptive;
- Risk Overview still shows the prototype's fixed score of 84 (ADR 10);
- the basket is capped at 40;
- C4 uses only shared sessions;
- giotto-ph computes in single precision.

---

## Appendix A: C22 commands (task 13, step 4)

Run in Git Bash on the lab PC, from the repository root.
1. Do DEV first (`ENV=dev`, `PAGE=develop`, with `--write-expected`), and commit `contracts/fixtures/c22/expected-report.json`.
2. After that is promoted, do TEST (`ENV=test`, `PAGE=test`, without `--write-expected`). Record the run id, the date and the output.

Afnan approves each run first. The run must be QSFLT's first ingestion in that environment.

```bash
# 0. Environment, sign-in (type the password; never paste it with other lines)
ENV=dev; PAGE=develop            # on TEST: ENV=test; PAGE=test
API=$(curl -s "https://$PAGE.quantsim-4hz.pages.dev/config.json" | python -c "import json,sys; print(json.load(sys.stdin)['apiBaseUrl'].rstrip('/'))")
export QS_USERNAME=test.admin
IFS= read -rs QS_PASSWORD
export QS_PASSWORD
login() { python -c 'import json,os; print(json.dumps({"username": os.environ["QS_USERNAME"], "password": os.environ["QS_PASSWORD"]}))' | curl -s -X POST "$API/api/platform/auth/login" -H "Content-Type: application/json" --data @- | python -c "import json,sys; print(json.load(sys.stdin)['access_token'])"; }
TOKEN=$(login)                   # the token lasts 15 minutes; run this line again on a 401

# 1. No run may be waiting or running: both lines must print []
for s in queued running; do curl -s "$API/api/market/ingestion-runs?status=$s" -H "Authorization: Bearer $TOKEN"; echo; done

# 2. TEST only: stop the worker so it cannot claim the run
docker stop qs-test-market-worker-1

# 3. Add the test instrument (if this is refused, stop and ask Afnan; never use a real symbol)
curl -s -X POST "$API/api/market/instruments" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"symbol": "QSFLT", "name": "QuantSim planted-fault test instrument", "sector": "Test", "exchange": "XNYS", "asset_class": "equity", "notes": "C22 only; generated data"}' | tee qsflt-instrument.json; echo
export QSFLT_ID=$(python -c "import json; print(json.load(open('qsflt-instrument.json'))['id'])")
echo "QSFLT id: $QSFLT_ID"

# 4. Copy the dataset into the market container
docker exec -i qs-$ENV-market-1 sh -c 'mkdir -p /tmp/c22 && cat > /tmp/c22/QSFLT.json' < contracts/fixtures/c22/QSFLT.json

# 5. Ingest it with the fixture vendor
docker exec -e QS_VENDOR=fixture -e QS_FIXTURE_DIR=/tmp/c22 -e QS_INGEST_OUTLIER_POLICY=flag -e QS_INGEST_OUTLIER_LOG_RETURN=0.405 \
  qs-$ENV-market-1 python -m qs_market run-once --mode backfill --start 2022-01-03 --end 2024-05-22 --symbol QSFLT

# 6. Only once step 5 printed "status": "succeeded": retire the instrument at once, so the
#    scheduler and the basket pickers skip it. A retired instrument is never ingested again and
#    cannot be reactivated, so if step 5 failed, repeat steps 4 and 5 first (see below)
curl -s -X POST "$API/api/market/instruments/$QSFLT_ID/retire" -H "Authorization: Bearer $TOKEN"; echo

# 7. TEST only: start the worker again
docker start qs-test-market-worker-1

# 8. The run id: the one succeeded run that run-once made for QSFLT over this window
RUN=$(curl -s "$API/api/market/ingestion-runs?limit=50" -H "Authorization: Bearer $TOKEN" | python -c "
import json, os, sys
runs = [r for r in json.load(sys.stdin)
        if r['requested_by'] == 'cli' and r['vendor'] == 'fixture' and r['mode'] == 'backfill'
        and r['instrument_ids'] == [os.environ['QSFLT_ID']]
        and (r['window_start'], r['window_end']) == ('2022-01-03', '2024-05-22')]
for r in runs:
    print(r['id'], r['status'], r['created_at'], file=sys.stderr)
done = [r for r in runs if r['status'] == 'succeeded']
if len(done) != 1:
    sys.exit(f'expected one succeeded QSFLT run, found {len(done)}')
print(done[0]['id'])")
echo "run id: $RUN"

# 9. The comparison (DEV: with --write-expected; TEST: without)
(cd services/risk && uv run --frozen python -m studies.c22.compare --base-url "$API" --run "$RUN" --write-expected)

unset QS_PASSWORD TOKEN
```

**Timing.** Don't run it near 22:30 or 09:30 UTC, when the TEST scheduler queues its daily and catch-up runs. `run-once` executes the oldest waiting run, which would then be the scheduler's; step 1 checks that none is waiting.

**DEV's embedded worker.** On DEV the market worker is embedded in `qs-dev-market-1` and cannot be stopped on its own. If it claims the run first, either step 5 says another worker holds the lock, or the run ends with a vendor error for QSFLT. DEV's worker uses Tiingo, which doesn't know QSFLT, so that costs one request of the shared key. Either way nothing is stored. Leave QSFLT active and repeat steps 4 and 5 until step 5 prints `"status": "succeeded"`, then do step 6. Step 8 lists any failed runs too and picks the one that succeeded.
