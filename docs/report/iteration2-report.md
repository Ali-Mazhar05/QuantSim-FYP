# QuantSim: Iteration 2 report

Assembled from the project (C18) on 5 Dec 2026, from `develop` at `2913c4b`, Jenkins build 154 of
`develop`, deployed to DEV and verified.

The report has two parts:

- **Part I** holds the cross-lane items that file 09, section 2 of the Lane C handoff asks for. Each
  is generated from, or checked against, the repository.
- **Part II** is the three lane chapters, as they stand on `develop`:
  - `docs/report/lane-a.md`: the trading engine and the platform (Ali);
  - `docs/report/lane-b.md`: replay, simulation and the frontend kit (Afnan);
  - `docs/report/lane-c.md`: quantitative methods (Hamza).

**Order and format.** This draft follows the order of the C18 items. The submitted document follows
the faculty template used for the Mid Report, converted to PDF the way the Mid Report was.
<needs: the faculty template of the Mid Report, and how it was converted to PDF, from Ali>

**Final chapters.** Lane A's chapter is final as of `develop` at `4ad53db` (6 Dec 2026), A20
included; its test counts were brought up to that commit. Lane B's chapter is dated 22 Nov 2026;
its requirement rows were brought up to the evidence on 6 Dec 2026 (B-FR-21, B-NFR-03, 10, 12, 13,
14 and 16). Their other figures are quoted as the chapters state them. <needs: Afnan's
confirmation that `lane-b.md` is final>

# Part I: Cross-lane items

## 1. Requirements summary

The totals of the three traceability tables, each lane in its own chapter's legend:

- **Lanes A and C** use Implemented, Partial and Pending.
- **Lane B** uses pass, partial and not proved ("it cannot be tried yet").

| Table | Source | Implemented or pass | Partial | Pending or not proved | Rows |
|---|---|---|---|---|---|
| A-FR | `lane-a.md` 4.1 | 21 | 1 | 0 | 22 |
| A-NFR | `lane-a.md` 4.2 | 17 | 0 | 0 | 17 |
| B-FR | `lane-b.md` 4.1 | 20 | 1 | 0 | 21 |
| B-NFR | `lane-b.md` 4.2 | 15 | 0 | 1 | 16 |
| C-FR | `lane-c.md` 7.1 | 17 | 5 | 0 | 22 |
| C-NFR | `lane-c.md` 7.2 | 15 | 0 | 0 | 15 |
| **All functional** | | **58** | **7** | **0** | **65** |
| **All non-functional** | | **47** | **0** | **1** | **48** |
| **All** | | **105** | **7** | **1** | **113** |

What is still partial or not proved, by lane:

- **Lane A:** A-FR-22, the `v0.2.0` promotion to `main`, held for the 23 Dec release.
- **Lane B:**
  - B-FR-07: the live stream, cut by design (the Replay page polls).
  - B-NFR-16 (not proved): three consecutive green spine runs; TEST builds 41 and 42 are two.
- **Lane C:**
  - C-FR-18, 19 and 20: TEST evidence from Ali.
  - C-FR-21: the host line.
  - C-FR-22: this report's gaps.

## 2. Entity-relationship diagrams

Each service's `scripts/erd.py` writes `docs/diagrams/<service>_db.md` from the service's SQLAlchemy
table definitions. Each service's `tests/test_erd.py` fails when the committed diagram differs from
the regenerated one, or when a table is missing from it.

`platform_db` is left out. `market_db` is included because its ERD already exists.

| Database | Diagram | Generator | Check | Result |
|---|---|---|---|---|
| `market_db` | `docs/diagrams/market_db.md` | `services/market/scripts/erd.py` | `services/market/tests/test_erd.py` | 2 passed |
| `trading_db` | `docs/diagrams/trading_db.md` | `services/trading/scripts/erd.py` | `services/trading/tests/test_erd.py` | 2 passed |
| `simulation_db` | `docs/diagrams/simulation_db.md` | `services/simulation/scripts/erd.py` | `services/simulation/tests/test_erd.py` | 2 passed |
| `risk_db` | `docs/diagrams/risk_db.md` | `services/risk/scripts/erd.py` | `services/risk/tests/test_erd.py` | 2 passed |

The results are from `uv run --frozen pytest tests/test_erd.py` in each service on `develop` at
`2913c4b`, 5 Dec 2026. Each test also runs in that service's CI on every pull request.

## 3. Engine sequence diagram

`docs/diagrams/engine-sequence.md` is a Mermaid sequence diagram of one backtest run, drawn from
`services/trading` and the K1 queue. It runs from the submit, through the job, the engine and the
one-transaction-per-session store, to the events and projections. Its sources are listed in the
file.

Reviewed against the code on `develop` at `4ad53db` (6 Dec 2026). The submit, the claim, the
activation and resume, the one-transaction-per-session store, the outbox events and the job's
ending match the code. The review added the paced-run wait before each session (A20), and notes on
the ensemble job and tracing.

## 4. Job state diagram

`docs/diagrams/job-states.md` is a Mermaid state diagram of the K1 job states, drawn from
`libs/qs_template/src/qs_template/jobs.py`:

- `queued` → `running` → `succeeded` or `failed`;
- a lease lost and reclaimed;
- attempts and fencing;
- how trading, simulation and risk end a job that cannot succeed.

Reviewed against `libs/qs_template/src/qs_template/jobs.py` on `develop` at `4ad53db` (6 Dec
2026). The states, the claim rule (oldest claimable, `SKIP LOCKED`, last-attempt expiry marked
failed first), the fencing of heartbeat, complete and fail, and the defaults (60 s lease, 3
attempts) match the code. The review added the `engine.ensemble` kind and the simulation row.

## 5. Design evolution

### 5.1 Architecture decision records

One row per ADR in `docs/adr/`. Status and date are from each record's own header.

| ADR | Decision | Owner | Status, date | Source |
|---|---|---|---|---|
| 01 Pull-based tick interface | Consumers pull ticks of one schema, `market.tick.v1`, by `after_seq`. Historical replay and simulation paths look the same to the engine | Lane B | Accepted, 2026-11-17 | `docs/adr/0001-pull-based-tick-interface.md` |
| 02 Correlated synthetic market | Shocks correlated by a Cholesky factor of the C4 correlation; exact GBM, OU and Merton discretisations; output independent of the worker count | Lane B (maths from Lane C's K5) | Accepted, 2026-11-17 | `docs/adr/0002-correlated-synthetic-market.md` |
| 03 Path storage | Every value kept up to 252,000 per instrument and 10 instruments; above that, the seed, configuration and per-step quantiles, with paths regenerated bit for bit on demand | Lane B | Accepted, 2026-11-17 | `docs/adr/0003-path-storage.md` |
| 04 Execution timing | Daily bars; market orders fill at the next session's open with adverse slippage; limit orders rest from `t + 1` and expire | Lane A | Accepted, 2026-11-20 | `docs/adr/0004-execution-timing.md` |
| 05 Strategy type | A `kind` plus typed `params`; four built-in kinds; a strategy is locked once a portfolio has run it | Lane A | Accepted, 2026-11-20 | `docs/adr/0005-strategy-type.md` |
| 06 Prototype UI additions only | The approved prototype layout stays; pages change only by named additions. Amended for the TDA page's four additions (Lane C, 2026-12-02) | Lane B | Accepted, 2026-11-17 | `docs/adr/0006-prototype-ui-additions-only.md` |
| 07 TDA basket and score | Basket 8 to 40; chunked C4 calls; the distance, Rips persistence, grid, landscapes, score, transitions, roles, versions and failures of the TDA pipeline (D1 to D10) | Lane C | Accepted, 2026-12-02; amended 2026-12-05 (D6, D10) | `docs/adr/0007-tda-basket-and-score.md` |
| 08 Prices | Ticks use split- and dividend-adjusted prices; an xxh3 source fingerprint over the served values changes with a revision or a restatement | Lane B | Accepted, 2026-11-17 | `docs/adr/0008-prices.md` |
| 09 Service tokens | Workers call through K3 with short-lived platform client-credential tokens; the DEV static token works in local and dev only | Lane A | Accepted, 2026-11-20 | `docs/adr/0009-service-tokens.md` |
| 10 Scope cut | News ingestion and dashboard projections move to Iteration 3; six pages stay on mock data | Lane C | Accepted, 2026-12-02 | `docs/adr/0010-scope-cut.md` |

The index in `docs/adr/README.md` still lists ADRs 01, 02, 03, 06 and 08 as Proposed, while each
record's own header says Accepted. Those rows are Lane B's to correct.

### 5.2 Design changes since the Mid Report

The rows come from each lane chapter's own table or list:

- Lane A: section 6.2.
- Lane B: section 6.
- Lane C: section 12.

| Lane | Area | Then | Now | Reason | Source |
|---|---|---|---|---|---|
| A | Market input | Tick replay (Binance ticks in `docs/iteration-plan.md`) | Daily adjusted bars through the pull-based tick port; next-open execution | ADRs 01, 04, 08: one data shape for replay and simulation, and no look-ahead | `lane-a.md` 6.2 |
| A | Metrics | Computed in the trading service | Formulas from `qs_quant.metrics` (K6); trading stores and serves them | One implementation of the maths | `lane-a.md` 6.2 |
| A | Service base | Each service hand-built | K1 job queue, K2 scaffold, K3 client shared by every new service | Three services built in parallel in one iteration | `lane-a.md` 6.2 |
| A | Strategy model | Not fixed | Built-in kinds with typed params, locked after a run | ADR 05: reproducibility from the stored spec | `lane-a.md` 6.2 |
| A | Run control | One run per request | Idempotent submit, one active run per portfolio, permanent and transient job failures (#105) | Found while building the live check | `lane-a.md` 6.2 |
| A | Delivery | Promotion gated by smoke tests | Playwright DEV gate before TEST, live checks on every DEV deploy, content-hashed images, Jenkins on the lab PC | Iteration 1 follow-up; the lab PC's slow network | `lane-a.md` 6.2 |
| A | Scope | News ingestion and dashboard projections in Iteration 2 | Deferred | ADR 10 | `lane-a.md` 6.2 |
| A | Reference data | Each service asks market for instruments | Each service keeps `instrument_ref`, fed by market's instrument events (#138) | Fewer cross-service calls | `lane-a.md` 6.2 |
| A | API errors | FastAPI defaults | One `application/problem+json` format, checked by Schemathesis (#139) | The documents did not match what the services sent | `lane-a.md` 6.2 |
| B | Replay feed | (built in Iteration 2) | A large window is read by session; symbols ordered by code point | A page of 40 × 2,900 sessions under 2 s (DL-031) | `lane-b.md` 6 |
| B | Activation | (built in Iteration 2) | Idempotent in effect; a ready environment is served | Repeated activations are safe | `lane-b.md` 6 |
| B | Stress scenarios | (built in Iteration 2) | Volatility multipliers act inside the generators, not on the shocks afterwards | The Itô correction and the OU noise follow the stressed volatility (DL-043) | `lane-b.md` 6 |
| B | Stressed runs | (built in Iteration 2) | A stressed run reads its inputs from its parent, nothing from the market | It differs from its parent only by the stress (DL-043) | `lane-b.md` 6 |
| C | Basket | 8 to 250 | 8 to 40 | C4's 40-instrument limit (ADR 07 D1) | `lane-c.md` 12 |
| C | Correlation input | One batched call | Chunked calls, restarting on the last window's date | C4's limits and market's response time (D2) | `lane-c.md` 12 |
| C | Start role | "Quant" | The platform's `run_tda` capability (analyst and up) | One rule (D8) | `lane-c.md` 12 |
| C | Libraries | giotto-ph, persim and numba | giotto-ph; persim in tests; no numba | Nothing needs numba (D4) | `lane-c.md` 12 |
| C | Landscapes | persim | Own NumPy code, tested against a reference | Exact control of the grid and k (D5) | `lane-c.md` 12 |
| C | Score history | 252 sessions | ⌈252 / step⌉ windows | Windows are the unit of the score (D6) | `lane-c.md` 12 |
| C | Events | `tda.window.scored` | `tda.completed` and `regime.transition` | Nothing consumes per-window events | `lane-c.md` 12 |
| C | Test accounts | Created through the admin API | Seeded by the platform on every DEV and TEST deploy | Passwords only in encrypted secrets | `lane-c.md` 12 |
| C | Purity rule | import-linter | A test in CI | The same rule, already in place | `lane-c.md` 12 |
| C | C22 dataset | Real AAPL bars | Generated `QSFLT` bars with the same eight faults | Real vendor data may not be committed | `lane-c.md` 12 |
| C | Studies | Notebooks | Scripts writing Markdown | They run in CI | `lane-c.md` 12 |
| C | Scope | News and dashboard projections | Iteration 3 (ADR 10) | Load, and evidence over breadth | `lane-c.md` 12 |

## 6. Test results

The figures are as each chapter states them, with its own date and build.

| Lane | What | Result | Source |
|---|---|---|---|
| A | Trading service | 517 test functions in 62 files (`4ad53db`): unit 328, property 11, contract 41, database 55, API 74, service and export 8 | `lane-a.md` 5.1 |
| A | Coverage of `qs_trading` | 95% (3,608 statements, 167 not run; build PR-139) | `lane-a.md` 5.1 |
| A | Engine, submit and reads on DEV | 40 × 252 momentum in 4.0 s; 100 submits p95 5 ms; 100 reads p95 6 ms (develop build 109) | `lane-a.md` 5.3 |
| A | Determinism live | J2 parity on DEV (builds 109, 127, 131); both lanes' spines passed on TEST (build 39) | `lane-a.md` 5.2, 5.4, 4.2 |
| B | Market service | 481 passed in CI; 601 with the recorded corpus, run locally | `lane-b.md` 5 |
| B | Simulation service | 427 passed | `lane-b.md` 5 |
| B | Frontend (22 Nov) | 21 test files, 194 tests | `lane-b.md` 5 |
| B | Migrations | market 0001 to 0005 and simulation 0001 to 0003 up, down and up | `lane-b.md` 5 |
| B | Generators | 100% branch coverage | `lane-b.md` 5 |
| C | Risk service | 197 cases: 196 passed, 1 skipped (the C22 expected report); `qs_risk/domain` coverage 100% | `lane-c.md` 8 |
| C | qs_quant (K5, K6) | 113 passed; coverage 98.33% | `lane-c.md` 8 |
| C | Frontend (4 Dec, #250) | 23 files, 224 tests | `lane-c.md` 8 |
| C | DEV gates | The risk live check (builds 148 to 154) and the TDA page step (builds 150 to 154) passed on every deploy | `lane-c.md` 6 |

**Studies:**

| Study | Result | Source |
|---|---|---|
| K5 recovery (50 replications per model) | All ten parameters pass coverage (90% to 100%) and bias (at most 0.50 standardised) | `docs/report/k5-recovery.md` |
| C16 TDA validation | The landscape norms differ from both null models (p = 0.010, 200 permutations). The score falls with volatility and is not a forecast. Feb–Mar 2020 not flagged | `docs/report/tda-validation.md` |
| C23 performance (DEV build 153) | Every claim with a target passed: engine p95 4.7 s (limit 60 s), TDA p95 14.4 s (limit 5 min), every API p95 at most 307 ms. Monte Carlo 10,000 × 252: p50 2.7 s | `docs/report/performance.md` |

The frontend counts differ between lanes because each is a snapshot on a different date:

- 153 in Lane A's chapter;
- 194 on 22 Nov;
- 224 on 4 Dec.

## 7. GenAI and tool disclosure

Each lane chapter's disclosure section, merged:

- **Lane A (Ali):** <needs: Ali's disclosure; `lane-a.md` section 8 says "To be completed by Ali">
- **Lane B (Afnan):** <needs: Afnan's disclosure; `lane-b.md` has no disclosure section yet>
- **Lane C (Hamza):** Claude Code, Anthropic's coding assistant, as an assistant on Hamza's own plan and specification (the Lane C handoff pack). It assisted with the code and the tests the task prompts named, ran the check scripts, reviewed the commit messages and pull-request descriptions, drafted the chapter and this assembly from the evidence, and made the review's fixes (#262). It never saw a password or secret and never merged without Hamza's approval. Its output was checked by the local checks, Jenkins, the DEV gate, the maths tests and the validation study. The full text is `lane-c.md` section 15.

## 8. Contribution record (Tables 12 and 25)

Merged pull requests per member, from
`gh pr list --state merged --author <login> --limit 500` on 5 Dec 2026. The Iteration 2 column
counts PRs merged from 16 Nov 2026.

| Member | Lane | Merged PRs, all | First to last | Iteration 2 (feature, lane, other) | Areas | Rows |
|---|---|---|---|---|---|---|
| Ali | A | 181 | #1 (7 Oct) to #227 (26 Nov) | 132 (85, 26, 21) | Trading engine and pages, platform kit (K1 to K3), CI and delivery, K5 and K6 | `lane-a.md` 7, `lane-c.md` 14 |
| Afnan | B | 40 | #55 (14 Oct) to #237 (3 Dec) | 27 (24, 1, 2) | Replay, simulation service, frontend kit and simulation pages | `lane-b.md` (no table yet) |
| Hamza | C | 32 | #228 (1 Dec) to #262 (5 Dec) | 32 (16, 15, 1) | ADRs 07 and 10, risk service, TDA maths, TDA page, studies, C22 | `lane-c.md` 14 |

Every member has merged pull requests in their own area (release criterion 10):

- Ali: Lane A's rows in `lane-a.md` section 7.
- Afnan: #78, #177, #179 to #181 and #186 to #189 in replay, the simulation service and its pages.
- Hamza: #229 to #262 in Lane C's files.

<needs: Afnan's member rows for Tables 12 and 25, which `lane-b.md` does not have yet>

# Part II: Lane chapters

1. `docs/report/lane-a.md`: Lane A, trading engine and platform.
2. `docs/report/lane-b.md`: Lane B, replay, simulation and the frontend kit.
3. `docs/report/lane-c.md`: Lane C, quantitative methods.

# Gaps to fill

Every `<needs: ...>` in this report, in one list. The no-placeholder check (`grep -n -E
"TODO|TBD|lorem|XX|<needs:" docs/report/*.md`) passes once these and the gaps listed at the end of
`lane-c.md` are filled:

1. The faculty template of the Mid Report, and how it was converted to PDF (Ali).
2. Confirmation that `lane-b.md` is final (Afnan).
3. Ali's GenAI and tool disclosure.
4. Afnan's GenAI and tool disclosure.
5. Afnan's member rows for Tables 12 and 25.
