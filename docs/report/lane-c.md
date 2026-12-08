# Lane C: Quantitative Methods

## 1. Header

Chapter, Iteration 2 (window 16 Nov to 23 Dec 2026). State of the code: `develop` at `2913c4b`
(after #257), 5 Dec 2026. Jenkins build 154 of `develop` deployed it to DEV and set
`quantsim/dev-verified`, and the risk service on DEV reports version `0.1.7`, content hash
`a29240a7ad17`. Every Lane C task of the plan is merged except this chapter and the report
assembly (C18).

**Partial, and why.** Each item waits on work done on TEST or on the lab PC, which Ali runs:

- **C-FR-18:** the TEST coverage report.
- **C-FR-20:** the planted-fault runs on DEV and TEST.
- **C-FR-21:** the lab PC's specification for the performance table.
- **C-NFR-15:** the page screenshot beside the prototype's.
- **C-FR-22:** complete when the gaps listed at the end of this chapter are filled.

## 2. Scope

Lane C is the mathematics lane:

- the calibration (K5) and metrics (K6) libraries in `libs/qs_quant`;
- the TDA maths core, the risk service and `risk_db`;
- the TDA Analysis page;
- data readiness of the 40-name universe (D1);
- the planted-fault check (C22);
- the validation (C16) and performance (C23) studies;
- the report assembly (C18);
- ADRs 07 and 10.

Out of scope for Iteration 2: stress runs with attribution, ML, alerts and the composite risk
score (Iteration 3).

**The takeover.** Ali built K6 (#145) and K5 (#154) in the week of 16 Nov to unblock Lanes A and
B, before Lane C's work started. He also built the risk service scaffold (K2, #74) and its
service client (#226). The trading engine (#147) and the simulation service (Afnan, #181 and #186)
use K5 and K6. Everything else in this chapter was built in Lane C, by Hamza, from 1 Dec 2026
(#228 to #257, section 14).

## 3. Calibration and metrics (K5, K6)

Built by Ali (#145, #154). The derivations and the test that checks each claim are in
`docs/report/k5-maths.md`; this section summarises them.

**K5, calibration** (`qs_quant.calibration`, version 0.2.0). Each fit returns a `FitResult` with
estimates, standard errors, the log-likelihood and AIC, or a refusal code. A fit never raises an
exception.

- **GBM:** closed-form maximum likelihood on log returns: σ̂ = s / √Δ and μ̂ = m / Δ + σ̂² / 2, with
  Δ = 1/252. It is refused below 60 returns or for a constant series.
- **Ornstein–Uhlenbeck on log price:** AR(1) by OLS, mapped to (κ, θ, σ). It is refused unless the
  ADF test rejects a unit root at 5%, and the refusal names the p-value.
- **Merton jump diffusion:** bounded multi-start L-BFGS-B on a log-sum-exp likelihood, with
  standard errors from a numerical Hessian. It is refused below 500 returns, and a parameter on a
  bound gets a NaN standard error.

The GBM and OU fits equal an exact rational computation to 1e-12.

**Recovery study** (`docs/report/k5-recovery.md`, 50 replications per model, seeded). All ten
parameters pass:

| Measure | Required | Result |
|---|---|---|
| Coverage of the true value by estimate ± 2 SE | ≥ 85% (80% for Merton's λ and σJ) | 90% to 100% |
| Standardised bias | below 1 in absolute value | at most 0.50 (OU κ, its known small-sample bias) |

CI runs a shorter version on every build (GBM 50, OU 50, Merton 10 replications).

**K6, metrics and risk statistics** (`qs_quant.metrics`):

- total return, annualised volatility, Sharpe, maximum drawdown, turnover;
- historical VaR and CVaR, refused below 20 returns.

Fixture values match an exact reference to 1e-12. Property tests (200 examples each) check:

- invariance under scaling by ten;
- maximum drawdown in [0, 1];
- CVaR ≥ VaR;
- determinism.

Each function takes under 50 ms on 10,000 points. `qs_quant.metrics` imports NumPy only, so the
trading image needs no SciPy.

**Who uses them:**

- **Trading** stores a K6 metrics row for every run (A-FR-14, #147).
- **Simulation** fits with K5 and records `qs_quant_version` on every calibration (#181). It
  computes Monte Carlo VaR and CVaR with K6 (#186).

## 4. TDA method

The TDA method follows Gidea and Katz (2018). It reads rolling correlations between instruments as
a point cloud and tracks the shape of that cloud over time. ADR 07 fixes every choice (decisions D1
to D10). The code is in `services/risk/src/qs_risk/domain/tda/`: pure NumPy, SciPy and giotto-ph,
with no I/O, clock or randomness. Each public function's docstring gives its formula and a
reference.

1. **Input (D2).** C4 (the market service's correlation API) returns rolling Pearson correlations
   of adjusted log returns: 60-session windows every 5 sessions by default, at least 20
   observations each.
2. **Cleaning and distance (D3).** While any correlation is undefined, the asset with the most
   undefined cells is dropped, and its symbol and C4's reason are recorded. A window with fewer
   than 8 assets left is skipped, with the reason stored. The distance is
   `D = sqrt(max(0, 2(1 − ρ)))`, made symmetric with a zero diagonal. It is the Euclidean distance
   between standardised return series, so it is a metric, with values in [0, 2] (Mantegna 1999).
3. **Persistence (D4).** Vietoris–Rips persistence in H0 and H1 comes from giotto-ph (Pérez et al.
   2021), a parallel implementation of Ripser (Bauer 2021). A simplex enters at its longest edge.
   Only finite pairs with death > birth are stored. The one infinite H0 bar is counted, not
   stored.
4. **Betti curves and landscapes (D5).** Both are computed on 200 points of [0, 2]. β_k(ε) counts
   the pairs alive at ε. The landscapes λ_1 to λ_5 of H1 follow Bubenik (2015), with
   `L1 = Σ_k ∫ λ_k` and `L2 = sqrt(Σ_k ∫ λ_k²)` by the trapezoid rule.
5. **Score (D6).** The current window's L1 is compared with the L1 of the M = ⌈252 / step⌉ windows
   before it (51 at step 5): `z = (L1 − mean) / sd`, clipped to [−50, 50], and
   `score = 100 / (1 + e^(−z))`. The score is null, with its reason, in three cases:
   - too little history;
   - no variation in the trailing windows;
   - a skipped window.
6. **Transitions (D7).** Between consecutive analysed windows,
   `d = sqrt(Σ_k ∫ (λ_k − λ_k,prev)²)`. A window is flagged when d exceeds the mean plus two
   standard deviations of the 52 distances before it, so nothing is flagged in the first 52
   windows.

**Why the score can be trusted as a computation:**

- **Stability.** The bottleneck distance between two diagrams is at most the perturbation of the
  input distances (Cohen-Steiner, Edelsbrunner and Harer 2007). A property test checks this on 200
  examples.
- **Order invariance.** Reordering the assets gives an identical diagram.
- **Toy shapes.** A unit square, a circle and two clusters give the hand-derived bars.

Section 9 covers what the score does and does not show about markets.

## 5. Implementation

**The risk service** (`services/risk`, package `qs_risk`) is built on the platform kit like
trading and simulation.

- **Ports and adapters.** The job depends on the `CorrelationSource` port. The deployed adapter
  reads C4 through K3's `ServiceClient` with a platform service token. It fetches in chunks of
  about 80 windows at 40 names, because C4 caps each call at 40 instruments, 250 windows and
  20,000,000 units of work (ADR 07 D2). A file adapter serves tests and offline runs.
- **The job.** `POST /api/risk/tda/analyses` checks the request and the caller's `run_tda`
  capability, stores the analysis and queues a `tda.analysis` job (K1). It needs an
  `Idempotency-Key` and answers 202.
  - The worker fetches the windows, then stores each one **in one transaction**: the window row
    with its dropped assets or skipped reason, the distance matrix, the persistence pairs, the
    Betti curves, the landscape and norms, the score, and the transition with its flag.
  - A crashed job resumes at the first window not yet stored. It first checks that each stored
    window's dates and C4 fingerprint equal those fetched again, and fails the analysis if the
    market's data changed in between, so one analysis never mixes two versions of the data (#262).
  - The end of the analysis and its `tda.completed` outbox event commit together. A flagged window
    also writes a `regime.transition` event, in that window's transaction. Both events have JSON
    schemas in `contracts/events/`, with samples.
  - A request C4 refuses for good fails the analysis with C4's reason, and so does a range that
    holds no window. Anything else is retried by K1, and the last attempt records why it failed
    (ADR 07 D10 and its amendment).
- **`risk_db`.** Beside the kit's `job`, `outbox` and `processed_events` tables, it has eight
  TDA tables: `tda_analysis`, `tda_window`, `distance_matrix`,
  `persistence_diagram`, `betti_sequence`, `persistence_landscape`, `topological_risk_score` and
  `regime_transition`.
  - CHECK constraints guard the rules, for example `tda_analysis_basket_size` for 8 to 40
    instruments, and the score range. The score's rule also requires a score or a reason in every
    row (`score IS NOT NULL` in its check): as specified, the database would have accepted a row
    with neither.
  - `ci/scripts/migration-check.sh risk` applies the migration up, down and up again.
  - The ERD is generated from the table definitions into `docs/diagrams/risk_db.md`, and
    `tests/test_erd.py` fails when it is stale.
- **The API.** Every route of `/api/risk/tda/analyses` reads a stored row: the list, one analysis,
  its windows, each window's distance, diagram, Betti and landscape artifacts, the scores and the
  transitions.
  - Lists page by cursor.
  - A skipped window's artifact answers 409.
  - Any signed-in role may read (ADR 07 D8).
  - The OpenAPI document is exported and turned into the frontend's types.
- **The page** (`frontend/src/pages/tda/`) shows the prototype's seven stages from the stored
  artifacts of the chosen analysis and window: returns, rolling correlation, distance matrix,
  Vietoris–Rips complex, persistent homology, persistence landscape and the topology risk signal.
  - The ADR 06 amendment allows four additions on this page only: an analysis picker, a window
    picker, a start form and a threshold slider on stage 4.
  - Viewers can open the page but get no start control.
  - Stage 1 shows the basket and the dropped assets, not returns, because every number shown must
    come from a stored row (ADR 07).

| The page on DEV (8 names, window 12, stage 1) | The prototype |
|---|---|
| ![The TDA Analysis page on DEV](figures/tda-page-dev-returns.png) | ![The prototype's TDA Analysis page](../presentation/screenshots/28-flow-13-tda-returns.png) |

*The TDA Analysis page on DEV, 5 Dec 2026, beside the prototype's (C-NFR-15). The layout is the
prototype's; the analysis and window pickers and "New Analysis" are the ADR 06 amendment's
additions.*

## 6. How the work is gated

- **Before a push.** `ci/scripts/python-ci.sh services/risk` runs in the pinned CI image:
  - ruff, ruff format and mypy `--strict`;
  - pytest with `filterwarnings = error`, the database tests on a throwaway TimescaleDB, and
    Hypothesis under the `qs` profile (200 derandomised examples);
  - a coverage gate of 95% on `qs_risk/domain`.

  `ci/scripts/migration-check.sh risk` runs when the schema changes, and the frontend's lint, type
  check, tests and build run when the page changes. Preflight runs the same checks.
- **Every pull request.** Jenkins builds it with the same scripts and the secret scan: a feature
  PR gets a branch build and a merge build, a lane PR a merge build. A feature PR merges into `lane/c-quant` only when green. A lane PR then brings
  the lane into `develop`.
- **Every DEV deploy** (Jenkinsfile Deploy stage). After the smoke checks:
  - The DEV Playwright gate runs `frontend/e2e/dev-smoke/lane-c-tda.spec.ts`. It steps through the
    seven stages of a real 8-name analysis, checks that each chart drew what the API stored, and
    checks that the score shown is the API's.
  - `ci/scripts/risk-live-check.sh dev` checks the role rules, runs a small analysis and its
    artifacts, and times 30 artifact reads, 30 score reads and 30 submits against the C-NFR-06
    limits.

  A failure in either fails the deploy, so `quantsim/dev-verified` is not set. Builds 148 to 156
  each ran the live check and were verified; builds 150 to 156 also ran the TDA page step.

## 7. Requirements traceability

Status: **Implemented** (the acceptance test is in code and green in Jenkins), **Partial** (part
of the acceptance test is in place; the rest is named), **Pending** (not yet built).

Path conventions:

- Test paths are under `services/risk/tests/` unless stated.
- K5 and K6 tests are under `libs/qs_quant/tests/`.
- `::name` is the test function.
- Build numbers are Jenkins builds of `develop`, each deployed to DEV and verified.

### 7.1 Functional requirements

| ID | Requirement (short) | Status | Proved by |
|---|---|---|---|
| C-FR-01 | GBM by closed-form MLE with SE, log-likelihood, AIC | Implemented (Ali, #154) | `calibration/test_gbm.py::test_fit_matches_the_exact_closed_form`, `::test_the_minimum_history_is_sixty_returns`, `::test_a_constant_series_is_refused`; `calibration/test_recovery.py::test_parameters_are_recovered` (CI: GBM 50, OU 50, Merton 10 replications); `docs/report/k5-recovery.md` (50 each); simulation stores what `fit_gbm` returns (`services/simulation/tests/test_calibrations_k5.py`, #181) |
| C-FR-02 | OU by AR(1), refused when not mean-reverting | Implemented (Ali, #154) | `calibration/test_ou.py::test_random_walks_are_refused_with_the_adf_p_value` (refused in at least 90% of 50 seeds), `::test_mean_reverting_series_are_accepted`, `::test_the_refusal_reason_names_the_p_value`, `::test_fit_matches_exact_ols_and_the_transform`, `::test_the_jacobian_matches_central_differences` |
| C-FR-03 | Merton by bounded multi-start MLE, Hessian SE, n < 500 refused | Implemented (Ali, #154) | `calibration/test_merton.py::test_the_minimum_history_is_five_hundred_returns`, `::test_a_fit_returns_every_parameter_inside_its_bounds`, `::test_a_parameter_on_a_bound_gets_a_nan_standard_error`; the recovery study (thresholds of 80% for λ and σJ) |
| C-FR-04 | Fits never raise on bad data | Implemented (Ali, #154) | `calibration/test_robustness.py::test_gbm_never_raises`, `::test_ou_never_raises`, `::test_merton_never_raises`, `::test_finite_but_wild_returns_give_a_fit_or_a_refusal` (Hypothesis) |
| C-FR-05 | Return, volatility, Sharpe, max drawdown, turnover | Implemented (Ali, #145) | `test_performance.py` (each `..._matches_exact...` against `tests/reference.py` and `fixtures/metrics_fixture.json`); `properties/test_metric_properties.py::test_scaling_by_ten_is_invariant_within_rounding`, `::test_max_drawdown_is_in_unit_interval_and_zero_when_sorted` (200 examples each); live: trading stores K6 metrics for every run (A-FR-14, #147) |
| C-FR-06 | VaR and CVaR | Implemented (Ali, #145) | `test_risk.py::test_var_cvar_match_exact`, `::test_fewer_than_twenty_returns_is_refused`; `properties/test_metric_properties.py::test_cvar_is_at_least_var`; live: every Monte Carlo run stores VaR95 and CVaR95 from K6 (B-FR-13, #186) |
| C-FR-07 | Correlations become a valid distance; undefined assets dropped and recorded | Implemented (#233, #240) | `tda/test_distance.py::test_the_distance_is_a_metric` (200 examples), `::test_a_constant_asset_is_dropped_with_its_reason`, `::test_fewer_than_8_assets_skip_the_window_with_a_reason`; `test_tda_job.py::test_every_window_stores_every_stage` (stored `dropped`); live: the risk live check's `evidence:` line on every DEV deploy since build 148; build 155: `analysis 8c3e1c99-0553-4ebd-8699-051c98acd715, windows 62, skipped 0` |
| C-FR-08 | Vietoris–Rips persistence H0 and H1 per window | Implemented (#231, #233) | `test_tda_library.py::test_a_unit_square_has_one_h1_bar_born_at_1_dying_at_root_2`; `tda/test_persistence.py::test_a_circle_has_one_long_h1_bar`, `::test_two_clusters_give_beta0_of_2_at_the_gap_scale` |
| C-FR-09 | Order invariance and stability | Implemented (#233) | `tda/test_persistence.py::test_reordering_assets_gives_an_identical_diagram`, `::test_bottleneck_distance_is_at_most_the_perturbation` (200 examples each) |
| C-FR-10 | Betti curves and landscapes k = 1..5 with L1, L2 | Implemented (#233) | `tda/test_betti.py::test_betti_counts_match_a_hand_checked_diagram`; `tda/test_landscape.py::test_landscape_levels_match_hand_values`, `::test_norms_of_a_single_pair_match_closed_forms`, `::test_fast_landscape_equals_the_reference` |
| C-FR-11 | Analysis on a basket of 8 to the cap (40, ADR 07) | Implemented (#235, #240). The guide's cap of 250 and the plan's "251 → 422" became 40 and "41 → 422" by ADR 07 D1 | `test_schema.py::test_a_basket_of_7_is_refused_by_the_database`, `::test_a_basket_of_41_is_refused_by_the_database` (the error names `tda_analysis_basket_size`); `test_api_analyses.py::test_a_basket_of_7_is_refused_with_422`, `::test_a_basket_of_41_is_refused_with_422` |
| C-FR-12 | Batched correlations; every stage persisted per window | Implemented (#240). Chunked calls in place of one batched call (ADR 07 D2) | `test_tda_job.py::test_every_window_stores_every_stage`; `test_market_correlations.py::test_batches_equal_one_unlimited_call`, `::test_a_request_too_large_shrinks_the_chunk_and_retries`; live: 10 analyses of 40 names, 2015-01-02 to 2026-06-30, 60/5, 566 windows each, 13.3 s median and 14.4 s p95 from submit to succeeded, build 153 (`docs/report/performance.md`; last analysis `9a69e8e4-20d9-443b-94c5-d09ff2539b7d`: succeeded, 566 windows, 0 skipped, 50 flagged, read from DEV on 5 Dec 2026) |
| C-FR-13 | Score 0..100 or null with reason; identical reruns | Implemented (#233, #235, #240) | `tda/test_score.py::test_short_history_gives_null_with_a_reason`, `::test_scores_lie_between_0_and_100`, `::test_no_variation_gives_null_with_a_reason`, `::test_step_10_scores_once_26_windows_exist`, `::test_skipped_windows_keep_their_reason`; `test_tda_job.py::test_a_rerun_stores_identical_rows`; `test_schema.py::test_the_database_refuses_the_bad_row_and_names_the_rule` |
| C-FR-14 | Transitions flagged at mean + 2σ; event published | Implemented (#233, #244) | `tda/test_transition.py::test_no_flag_in_the_first_52_windows`, `::test_a_planted_change_is_flagged_within_2_windows`; `test_tda_job.py::test_a_planted_regime_change_is_flagged_within_2_windows` (one `regime.transition` outbox row); `test_events.py::test_samples_match_the_schemas`, `::test_the_payloads_the_job_writes_match_the_schemas` |
| C-FR-15 | Everything readable through the API; role checks; artifacts under 800 ms | Implemented (#242) | `test_api_roles.py::test_every_route_has_the_expected_status_per_role`; `test_api_reads.py` (10 tests: artifacts equal what the job stored, 404, 409, paging); `test_openapi_export.py::test_the_committed_openapi_document_matches_the_api`; live: artifact reads p95 307 ms (n = 30, build 153, `performance.md`); the risk live check on every DEV deploy since build 148 |
| C-FR-16 | Seven stages from stored artifacts; viewers read only | Implemented (#248, #250) | `frontend/src/pages/tda/TdaAnalysis.test.tsx` (13 tests: each stage shows the artifact the server sent; "a viewer can open the page and has no start control"; loading, empty, running, failed, data, skipped-window, error and 403 states); `frontend/src/demo/permissions.test.ts` ("lets a viewer open the TDA page, which hides the start form without run_tda"); `frontend/e2e/dev-smoke/lane-c-tda.spec.ts` in the DEV gate, builds 150 to 156 |
| C-FR-17 | Validation study | Implemented (#252): sensitivity, basket bootstrap, event study and both null models; nothing cut | `docs/report/tda-validation.md` from `services/risk/studies/tda_validation.py` (section 9); `test_validation_study.py::test_the_reduced_study_runs` |
| C-FR-18 | 40 names (2015–2026) and 5 demo names (2019–2024) with prices | Partial: DEV done (#238); TEST is Ali's run. The 5 demo names are among the 40 and inside the range | `docs/report/data-coverage-dev.md` (3 Dec 2026): 40 of 40 names pass, 115,560 of 115,560 expected XNYS sessions present (100.00%), no missing adjusted close, no duplicate; `test_coverage_report.py` (8 tests). <needs: `docs/report/data-coverage-test.md`, from Ali's `coverage_report.py --env test` run> |
| C-FR-19 | Demo accounts on TEST with the right roles | Implemented. A design change: `test.admin`, `test.quant`, `test.analyst` and `test.viewer` are created by the platform's `seed-test-users` on every DEV and TEST deploy, not through the admin API. The password lives only in the encrypted secrets | The TEST gate signs in as each account on every TEST deploy and checks `GET /api/platform/auth/me` (`frontend/e2e/demo-spine/accounts.spec.ts`, #274). Jenkins `test` build 44 (6 Dec 2026, `8b0c3dc`): `test.admin` admin, 23 capabilities; `test.quant` quant, 17; `test.analyst` analyst, 10; `test.viewer` viewer, 4 (view alerts, dashboards, market data and reports); all four active, ranks in order |
| C-FR-20 | Planted-fault report equals the stored expected report on TEST | Partial: the dataset, its tests and the comparison are merged (#254); the runs are Ali's | `contracts/fixtures/c22/QSFLT.json` (generated, seeded); `test_c22_dataset.py` (12 test functions, 19 cases: the faults sit where the market's rules plant them, and the market's gate catches each by its own rule); `services/risk/studies/c22/compare.py`. The rules themselves are proved locally by `services/market/tests/realdata/test_faults_in_real_data.py`, which CI skips because its vendor corpus is not committed. <needs: `contracts/fixtures/c22/expected-report.json` from Ali's DEV run> <needs: Ali's TEST run id, its date and the comparison's "0 differences"> |
| C-FR-21 | Performance claims with p50, p95 and confidence intervals | Partial (#256): every claim measured; the host line is missing | `docs/report/performance.md` from `services/risk/studies/performance.py`: n = 30 per claim (10 for the full TDA run), p50, p95 and a 2,000-resample seeded bootstrap 95% interval, DEV build 153, 5 Dec 2026 (section 11); `test_performance_study.py` (7 tests). <needs: the lab PC's CPU, cores, RAM and OS, from Ali> |
| C-FR-22 | Report evidence generated from the project | Partial: the ERDs, diagrams and tables are generated or built from the repository; the no-placeholder check still finds the gaps listed at the end | ERD tests of market, simulation, trading and risk (`services/*/tests/test_erd.py`, 2 each) pass on `develop` at `2913c4b`; `docs/report/iteration2-report.md` (design-evolution table from `docs/adr/`); `docs/diagrams/engine-sequence.md`, `docs/diagrams/job-states.md` |
| C-FR-23 | One filtration scale ε across the complex, homology and landscape stages; the complex and the loops (H1) alive at ε, computed by the service | Implemented (#294): ε is kept across windows; the service computes the complex from the stored distance matrix (DL-054, ADR 06 amendment of 8 Dec) | `tests/tda/test_filtration.py` (14 test functions, 16 cases: the unit square, hexagon and two-square cases; the live loops equal the stored H1 pairs alive at ε, 200 Hypothesis cases; a loop is alive at its stored birth with its edge drawn; reordering the assets gives the same complex); `test_api_reads.py::test_the_complex_is_computed_from_the_stored_distance_matrix`, `::test_a_scale_outside_0_to_2_or_missing_is_422`, and the 404, 409 and role tests; `frontend/src/pages/tda/TdaAnalysis.test.tsx` (the tests under "filtration scale ε": the complex at the default ε, a moved ε kept for every window, error and skipped window); live: the DEV gate and TEST spine step 4 (`frontend/e2e/dev-smoke/lane-c-tda.ts`) compare the complex drawn at the default ε and at 1.5 with the API's |
| C-FR-24 | The chosen ε drives the homology, landscape, flags and score; the headline is the regime-shift score, shown on Risk Overview and in the composite | Implemented (#296; the loop table, shift chart and study: `feature/c-regime-shift-demo`). The pre-registered study (ADR 07 D11) is run: inconclusive at the default ε and at 2 (section 9.1). DL-055, ADR 06 second and third amendments, ADR 10 amendment of 8 Dec | `tests/tda/test_scale.py` (11 test functions, 13 cases: each window's loops born by ε and their persistence; the cut diagram equals Ripser's with the threshold, 150 Hypothesis cases; at 2 the results are the stored pipeline's; the default is the median birth of each window's most persistent loop; a jump in the landscape gives a shift score above 99 and a flag; a window without a distance says why); `test_api_reads.py::test_the_signal_at_2_is_the_stored_scores_and_transitions`, `::test_the_signal_defaults_to_the_median_birth_of_the_most_persistent_loops`, `::test_the_landscape_at_a_scale_is_the_stored_diagram_cut_there`, `::test_a_signal_or_landscape_scale_outside_0_to_2_is_422`, and the role test; `frontend/src/pages/tda/TdaAnalysis.test.tsx` (15 tests under "filtration scale ε": the default and a moved ε, ε = 2, the diagram cut at ε, a flat landscape, the shift score and flags at ε, the published result, every loop of the window drawn at its own birth, a window with no loop, what changed in the loops, the chart of every window); `frontend/src/services/mock/compositeRisk.test.ts` (9 tests: the explanation by the change in loops, the live TDA lens, an unscored lens left out of the composite, the alert); `frontend/src/pages/risk/RiskOverview.test.tsx` (3 tests: the card shows the published score, the reason, never 84); `tests/test_shift_validation.py` (3 test functions, 6 cases: the study end to end on generated inputs and reproducible, the partial correlation, the verdict rule); `docs/report/tda-regime-shift.md`; live: the DEV gate steps 5 and 7 and the TDA card (`frontend/e2e/dev-smoke/lane-c-tda.ts`); `GET /api/risk/tda/analyses/9a69e8e4-20d9-443b-94c5-d09ff2539b7d/signal` on DEV, 8 Dec 2026 (develop `a09030e`): default ε 1.035, 566 windows, 35 flagged, as in the study; the window ending 2022-10-07 scores 97.9 with a landscape distance of 0.01288 against a threshold of 0.00809 |

### 7.2 Non-functional requirements

| ID | Requirement (short) | Status | Proved by |
|---|---|---|---|
| C-NFR-01 | K6 to 1e-12; K5 recovery; TDA hand values to 1e-12, persistence pairs to 1e-6 | Implemented | K6 `..._matches_exact` tests; `calibration/test_recovery.py::test_parameters_are_recovered` and `k5-recovery.md`; `tda/test_betti.py::test_betti_counts_match_a_hand_checked_diagram`, `tda/test_landscape.py::test_landscape_levels_match_hand_values`; persistence compared with `abs=1e-6` because giotto-ph computes in single precision (ADR 07 D4) |
| C-NFR-02 | No NaN or overflow on 10 years or ±50% returns | Implemented | `calibration/test_merton.py::test_extreme_returns_stay_finite`; `calibration/test_robustness.py`; the score clips z to [−50, 50] (`tda/test_score.py::test_scores_lie_between_0_and_100`) |
| C-NFR-03 | Bit-identical outputs; reruns identical | Implemented | `calibration/test_ou.py::test_determinism`, `calibration/test_merton.py::test_determinism`; `properties/test_metric_properties.py::test_every_metric_is_deterministic`; `tda/test_pipeline.py::test_the_pipeline_is_bit_identical_on_repeat`; `test_tda_job.py::test_a_rerun_stores_identical_rows` |
| C-NFR-04 | Invariance and stability on 200 Hypothesis examples each | Implemented | `tda/test_persistence.py::test_reordering_assets_gives_an_identical_diagram`, `::test_bottleneck_distance_is_at_most_the_perturbation` under the `qs` profile (200 derandomised examples) |
| C-NFR-05 | TDA 40 × ~550 windows < 5 min on DEV; Merton < 10 s for 2,520; K6 < 50 ms for 10,000 | Implemented | `test_timing.py::test_under_50_ms_for_10k_points`; `calibration/test_robustness.py::test_merton_fits_ten_years_in_under_ten_seconds`; `tda/test_tda_timing.py::test_550_windows_of_40_assets_in_under_120_seconds`; on DEV: 566 windows of 40 names, p95 14.4 s, 95% CI 13.3 to 14.4 s, n = 10, build 153 |
| C-NFR-06 | Submit 202 < 800 ms p95; artifacts < 800 ms; scores < 2 s p95 | Implemented (#246) | Risk live check on every DEV deploy since build 148, which fails the deploy when a p95 is over its limit; `performance.md` (build 153, n = 30 each, measured from outside the lab network): submit p95 71 ms, artifacts p95 307 ms, scores p95 230 ms |
| C-NFR-07 | qs_quant pure: no I/O, only NumPy, SciPy, statsmodels | Implemented. The guide's import-linter rule is enforced by a test in CI instead (ADR 07) | `test_package.py::test_library_imports_nothing_that_does_io`, `::test_metrics_need_numpy_only`; for TDA, `test_tda_library.py::test_domain_tda_imports_no_io` |
| C-NFR-08 | mypy strict; ≥ 95% coverage on qs_quant and domain/tda; formula docstrings | Implemented | `fail_under = 95` in `libs/qs_quant/pyproject.toml` and, for `*/qs_risk/domain/*`, in `services/risk/pyproject.toml`; `qs_risk/domain` at 100% (193 statements, preflight of #256); qs_quant at 98.33% (359 statements, 6 not run; `ci/scripts/python-ci.sh libs/qs_quant`, 113 passed, 5 Dec 2026); mypy `--strict` clean in both |
| C-NFR-09 | Version and input fingerprint on every calibration and analysis | Implemented: calibrations by Afnan (`qs_quant_version` in simulation, #181); analyses #240 | `test_tda_job.py::test_versions_and_fingerprints_are_recorded` (`tda_code_version`, `qs_quant_version`, C4's fingerprint per window) |
| C-NFR-10 | Basket capped by API and database | Implemented (#235, #240) | The C-FR-11 tests (7 and 41) |
| C-NFR-11 | Idempotent submit; outbox with state; bounded correlation fetch | Implemented (#240, #262) | `test_api_analyses.py::test_the_same_idempotency_key_returns_the_first_answer`, `::test_a_missing_idempotency_key_is_refused_with_422`; `test_tda_job.py::test_completion_writes_one_tda_completed_event_in_the_same_transaction`, `::test_a_market_answering_503_on_every_attempt_fails_the_analysis_with_a_reason`, `::test_a_job_failed_by_k1_shows_the_analysis_as_failed`, `::test_a_resume_after_the_market_data_changed_fails_instead_of_mixing_two_versions`, `::test_a_range_shorter_than_one_window_fails_the_analysis_with_a_reason`, `::test_an_unexpected_error_on_every_attempt_fails_the_analysis_with_its_type`; `test_market_correlations.py::test_batches_equal_one_unlimited_call` |
| C-NFR-12 | Role matrix per route; viewer cannot create; `risk` role reaches only `risk_db`; credentials only in encrypted secrets; secret scan | Implemented (#242; secret scan by Ali, #226) | `test_api_roles.py::test_every_route_has_the_expected_status_per_role`; `db/test_database_isolation_db.py::test_each_service_role_reaches_only_its_own_database`; credentials only in `deploy/secrets/*.enc.env` (SOPS); the "Secret scan" stage (`ci/scripts/secret-scan.sh`) on every pull request |
| C-NFR-13 | Risk image with the TDA library builds on Jenkins | Implemented (#231). giotto-ph is used, and persim only in tests; numba is not used (ADR 07 D4) | Build 139 (#232) built and deployed the image; `/api/risk/health` answers 200 on DEV (build 156, content hash `db9f38d08846`, checked 5 Dec 2026) |
| C-NFR-14 | Every estimate with uncertainty and n | Implemented for every study | `k5-recovery.md` (coverage, mean SE, 50 replications); `tda-validation.md` (moving-block bootstrap intervals, permutation p-values, n for every figure); `performance.md` (bootstrap interval of each p95, n) |
| C-NFR-15 | Page states; layout unchanged | Implemented (#248) | `TdaAnalysis.test.tsx` (loading, empty with and without `run_tda`, running, failed, data, skipped window, error, 403); the prototype layout is kept, apart from the four additions of the ADR 06 amendment: the DEV screenshot beside the prototype's in section 5 (`docs/report/figures/tda-page-dev-returns.png`, 5 Dec 2026) |

### 7.3 Summary

| | Implemented | Partial | Pending | Total |
|---|---|---|---|---|
| C-FR | 20 | 4 | 0 | 24 |
| C-NFR | 15 | 0 | 0 | 15 |

Partial: C-FR-18, 20, 21 and 22, each for the reason in its row.

## 8. Test results

### 8.1 Counts per level

**Risk service.** The counts are cases as pytest collects them, from the preflight of #262 on
5 Dec 2026: 196 passed and 1 skipped, in 3 min 8 s.

| Level | Files | Cases | What it covers |
|---|---|---|---|
| Unit: TDA maths | `tda/` (8), `test_tda_library.py` | 46 | Distance, persistence, Betti, landscapes, score, transitions, the pipeline, the timing, the library's toy shapes and purity |
| Property (Hypothesis, 200 examples each) | `tda/` | 6 | Metric axioms, order invariance, stability, fast against reference Betti and landscapes, score range |
| Database (TimescaleDB) | `test_schema.py`, `test_tda_job.py`, `db/test_database_isolation_db.py` | 52 | 38 schema cases: the models match the migrations, every constraint has a refusal test that names its rule, baskets of 7 and 41 are refused and 8 and 40 accepted, deletes cascade, and the scores table is a hypertable. 12 job cases: every stage stored, rerun identical, resume, planted change flagged, and the failures, including a resume after the market's data changed and a range with no window. Database isolation |
| API (on a real database) | `test_api_analyses.py`, `test_api_reads.py`, `test_api_roles.py`, `test_openapi_export.py`, `test_dependency_scope.py` | 26 | Submit, idempotency, basket limits, reads equal the stored rows, paging, 404 and 409, role matrix, the committed OpenAPI document |
| Contract and events | `contract/test_c4_contract.py`, `test_events.py` | 4 | The fields read from C4 are in the market's contract; event samples and job payloads match the schemas |
| Adapters and service | `test_market_correlations.py`, `test_composition.py`, `test_service.py`, `test_erd.py` | 23 | Chunked fetching against a fake C4 with the real limits, wiring, health, embedded worker, the ERD |
| Studies and scripts | `test_c22_dataset.py`, `test_coverage_report.py`, `test_performance_study.py`, `test_validation_fetch.py`, `test_validation_study.py` | 40 | C22 dataset and comparison (1 skipped until `expected-report.json` is committed), coverage report, performance study, validation study |
| **Total** | **29 files** | **197** | |

**Elsewhere:**

- **qs_quant (K5, K6, Ali):** 113 tests, all passed (`python-ci.sh libs/qs_quant`, 5 Dec 2026).
- **Frontend:** `TdaAnalysis.test.tsx` has 13 tests, and `permissions.test.ts` has one Lane C
  case. The whole frontend ran 224 tests in 23 files on #250.
- **Playwright:** `lane-c-tda.spec.ts` passed in 9.3 s against DEV before #250. Since then it runs
  in the DEV gate on every deploy.

### 8.2 Coverage

`qs_risk/domain` is at 100% (193 statements, none missed) in the preflight of #256. Its gate is
95%.

`qs_quant` is at 98.33% (359 statements, 6 not run) against its own 95% gate. That figure comes
from `ci/scripts/python-ci.sh libs/qs_quant` on 5 Dec 2026: ruff, format and mypy clean, 113
passed.

### 8.3 Determinism

- **Libraries.** The same input gives an identical result for every K5 fit (`test_determinism`)
  and every K6 metric (`test_every_metric_is_deterministic`).
- **The TDA pipeline.** It is bit-identical on repeat (`tda/test_pipeline.py`).
- **A rerun.** Running the job again on the same input stores identical rows in every table
  (`test_tda_job.py::test_a_rerun_stores_identical_rows`).
- **Derandomised examples.** Hypothesis runs derandomised, so the 200 examples of each property
  test are the same on every run.

### 8.4 Timings

| What | Where | Result | Limit |
|---|---|---|---|
| 550 windows of 40 assets through the pipeline | CI (`test_tda_timing.py`) | passes | 120 s |
| Merton on 2,520 returns | CI (`test_robustness.py`) | passes | 10 s |
| Each K6 function on 10,000 points | CI (`test_timing.py`) | passes | 50 ms |
| Full 40-name analysis, 566 windows | DEV, build 153 | p50 13.3 s, p95 14.4 s (n = 10) | 5 min |

## 9. Validation study (C16)

`docs/report/tda-validation.md`, generated by `services/risk/studies/tda_validation.py` on 5 Dec
2026.

- **Inputs.** The 40 names' C4 windows were fetched from DEV for every window length in
  {40, 60, 90, 120} and step in {1, 5, 10}. The returns run from 2015-01-05 to 2026-06-30.
- **Pipeline.** The windows went through the risk service's own code.
- **Uncertainty.**
  - Intervals come from a moving-block bootstrap (Künsch 1989; blocks of 20, 2,000 resamples).
  - Permutation p-values count the observed value as one of the permutations (Phipson and Smyth
    2010).
  - One seeded generator is used throughout (20261).

| Part | Result |
|---|---|
| Sensitivity (11 settings against 60 / 5) | The rank correlation of the scores runs from 0.39 (120 / 1) to 1.00, median 0.52. The flags agree much less (median Jaccard 0.07). Which windows are flagged depends on the settings as much as on the market |
| Basket bootstrap (200 baskets of 32 of 40) | Median 5–95% band width of 36.8 score points (n = 515 windows); the baseline lies inside its band in 98.8% of windows |
| Event study | Feb–Mar 2020: mean score 40.3 (n = 8, 34th percentile of comparable runs), peak 57.2 on 2020-02-04, **no window flagged**. Dec 2018: 39.8 (n = 4). 2022: 40.0 (n = 50), peak 90.0 on 2022-02-25, 2 flagged. Aug 2015 has no score (the first year is the trailing history) |
| Score against volatility | Spearman ρ of the score with the next 20 sessions' volatility: −0.24 [−0.39, −0.09] (n = 511). The last 20 sessions' volatility alone gives 0.51 [0.32, 0.65] |
| Null models (200 permutations, 566 windows) | Each asset shuffled in time: p = 0.010. Dates shuffled jointly: p = 0.010. With 200 permutations no p-value can be smaller |

**Conclusion.** The landscape norms differ from those of shuffled returns, so the pipeline detects
structure in the correlations.

The score is not a forecast:

- It *falls* when volatility rises, because in stress the names move together, the distances
  shrink and the H1 loops collapse.
- A plain volatility estimate ranks future volatility better than the score does.
- The score should be read with its basket band.

No window between February and April 2020 is flagged, and the parameters were not tuned to make
one. Gidea and Katz (2018) used a different point cloud and period, so this study neither confirms
nor refutes their result.

### 9.1 The regime-shift score: the pre-registered test (ADR 07 D11)

`docs/report/tda-regime-shift.md`, generated by `services/risk/studies/shift_validation.py` on 8 Dec
2026 from the inputs above (40 names, 60 / 5, 566 windows, fetched from DEV on 5 Dec). The test
was committed in ADR 07 D11 (`08a4d37`) before any result at a scale was computed. The analysis
default ε is 1.035.

| Scale | Partial Spearman ρ with the next 20 sessions' volatility, given the last 20 (n = 511) | Result | Flagged windows |
|---|---|---|---|
| The default ε | −0.02 [−0.11, 0.09] | Inconclusive | 35 |
| ε = 2 | −0.01 [−0.13, 0.13] | Inconclusive | 50 |

- **Primary.** Neither interval excludes zero, so by the rule fixed in advance the test neither
  supports nor contradicts the regime-shift score as a volatility signal, at either scale.
- **What it is not.** The plain rank correlation of the shift score at the default ε with the next
  20 sessions' volatility is −0.02 [−0.15, 0.13], against −0.24 for the L1 score (section 9), so it
  is not a disguised low-volatility reading. At ε = 2 it is −0.21 [−0.36, −0.05].
- **Secondary, reported and not scored.** At the default ε, Dec 2018 averages 63.9 (84th
  percentile, peak 77.4 on 2018-12-14) and Feb–Mar 2020 averages 52.5 (65th percentile, peak 80.1
  on 2020-03-18); neither has a flagged window. 2022 has 3 flagged windows, the highest 97.9 on
  2022-10-07.

**Conclusion.** The regime-shift score marks windows whose loops (H1) reorganise more than the
trailing year's moves. It is not shown to forecast volatility beyond what the last 20 sessions
already give, and the page and the risk cards say what changed in the loops rather than claim a
forecast.

## 10. Data readiness and the planted-fault result

**DEV (C-FR-18).** `docs/report/data-coverage-dev.md` was generated on 3 Dec 2026 by
`services/risk/studies/coverage_report.py` for the universe `tda-40` (30 equities, 10 ETFs) over
the XNYS sessions from 2015-01-02 to 2026-06-30. All 40 names pass:

- 115,560 of 115,560 expected sessions are present (100.00%);
- no bar lacks an adjusted close;
- no session is duplicated;
- no gap is open.

**TEST.** <needs: `docs/report/data-coverage-test.md`, produced by Ali with the same script>

**The planted-fault check (C22, C-FR-20).** Real vendor data may not be committed, so the dataset
is generated. `services/risk/studies/c22/make_dataset.py` (seed 20220103) writes
`contracts/fixtures/c22/QSFLT.json` in Tiingo's response format. It holds 600 XNYS sessions of a
GBM path for the test symbol `QSFLT`, from 2022-01-03 to 2024-05-22.

The eight faults of `services/market/tests/realdata/test_faults_in_real_data.py` are planted with
the same `apply_fault` rules:

- a negative price;
- low above high;
- a weekend date;
- an identical duplicate;
- a conflicting duplicate;
- a price jump;
- zero volume;
- a missing session.

Locally, `test_c22_dataset.py::test_the_market_gate_catches_each_fault_by_its_own_rule` runs the
market's own cleaning gate on the file and checks that each fault is caught by its own rule. The
price jump flags two outliers: the jump and the session after it.

`services/risk/studies/c22/compare.py` compares a stored ingestion run with the expected report,
ignoring ids and times, and prints every difference.

- <needs: `contracts/fixtures/c22/expected-report.json`, from Ali's run on DEV>
- <needs: Ali's TEST run id, its date and the comparison's output, "0 differences">

## 11. Performance (C23)

From `docs/report/performance.md`:

- **When.** DEV, Jenkins build 153, 5 Dec 2026, 09:05 to 09:11 UTC.
- **How.** The study ran with `services/risk/studies/performance.py`, through the gateway from a
  laptop outside the lab network.
- **Statistics.** Nearest-rank percentiles, and a percentile bootstrap of the p95 (2,000
  resamples, seed 20262).
- **Host.** <needs: the lab PC's CPU, cores, RAM and OS, from Ali>

| Claim | Target | n | p50 | p95 | 95% CI of the p95 | Result |
|---|---|---|---|---|---|---|
| Gateway round trip | none (the floor) | 30 | 64 ms | 78 ms | 71 to 93 ms | reference |
| Trading projection reads (A-NFR-03) | p95 < 2 s | 30 | 73 ms | 304 ms | 292 to 325 ms | pass |
| Engine, momentum 40 × 252 (A-NFR-01) | < 60 s | 30 | 3.6 s | 4.7 s | 4.6 to 4.7 s | pass |
| Monte Carlo 10,000 × 252, 5 names (B-NFR-03) | completes; measured | 30 | 2.7 s | 2.7 s | 2.7 to 3.7 s | measured |
| TDA 40 names, 60/5, 566 windows (C-NFR-05) | < 5 min | 10 | 13.3 s | 14.4 s | 13.3 to 14.4 s | pass |
| TDA artifact reads (C-NFR-06) | p95 < 800 ms | 30 | 71 ms | 307 ms | 79 to 311 ms | pass |
| TDA score reads (C-NFR-06) | p95 < 2 s | 30 | 77 ms | 230 ms | 83 to 313 ms | pass |
| TDA submit, 202 (C-NFR-06) | p95 < 800 ms | 30 | 68 ms | 71 ms | 70 to 72 ms | pass |
| Trading run submit, 202 (A-NFR-02) | p95 < 800 ms | 30 | 72 ms | 110 ms | 95 to 140 ms | pass |

No call or run failed.

- **The network.** Most of each latency is the network between the client and the lab PC.
- **Monte Carlo.** The run is stored as quantiles (above 252,000 values per instrument, ADR 03).
  That is why it takes 2.7 s rather than the 75 s of Lane B's 1,000 × 252 demo run, which stores
  every value.

## 12. Decisions and design changes since the Mid Report

ADR 07 (TDA basket and score) and ADR 10 (scope cut) are both Accepted, on 2 Dec 2026 (#229).

| What changed | Why | Requirement affected |
|---|---|---|
| Basket 8 to **40**, not 8 to 250; test 41 → 422 instead of 251 → 422 | C4 allows at most 40 instruments per call, and a correlation matrix cannot be split (ADR 07 D1) | C-FR-11, C-NFR-10 |
| **Chunked** correlation calls (about 80 windows at 40 names), not one batched call; a restart on the last window's date keeps the grid exact | C4's limits of 250 windows and 20,000,000 units of work per call; its work blocks the market service's event loop, and the tunnel cuts calls at 100 s (D2) | C-FR-12, C-NFR-11 |
| Starting an analysis needs the platform's **`run_tda`** capability (analyst, quant, admin), not the "Quant" role | One rule, the platform's existing capability map (D8) | C-FR-15, C-FR-16, C-NFR-12 |
| giotto-ph; persim in tests only; **no numba** | Nothing in the pipeline needs numba (D4) | C-NFR-13 |
| Landscapes in own NumPy code, tested against a slow reference, not persim | Exact control of the grid and of k; one less runtime dependency (D5) | C-FR-10 |
| "252 sessions" of history read as ⌈252 / step⌉ windows, at least min(30, M) of them scored | Windows are the unit the score is computed on (D6) | C-FR-13 |
| Events `tda.completed` per analysis and `regime.transition` per flag, not `tda.window.scored` | Nothing consumes per-window events; fewer outbox rows | C-FR-14 |
| Test accounts **seeded by the platform** on every DEV and TEST deploy, not created through the admin API | Passwords live only in the encrypted secrets; the accounts reset with each deploy | C-FR-19 |
| A **test** in CI enforces the purity rule, not an import-linter rule | The same rule, already in place for qs_quant | C-NFR-07 |
| The C22 dataset is **generated** (seeded GBM, test symbol `QSFLT`), not real AAPL bars | Real vendor data may not be committed; the faults are planted by the market test's own rules | C-FR-20 |
| Scripts under `services/risk/studies/` writing Markdown, not notebooks | They run in CI | C-FR-17, C-FR-21 |
| News ingestion and dashboard projections moved to Iteration 3; six pages stay on mock data (ADR 10) | Load, and evidence over breadth | none of Lane C's; the report must say which pages are mock |

**Cut order** (plan, file 04 section 4):

1. The C19 stretch: TDA on synthetic markets, and the return point cloud.
2. The `regime.transition` event.
3. The null-model part of C16.

Only the first was cut: C19 is not built. The event and the null models are built.

## 13. Known limits

- **The score is descriptive, not predictive** (section 9). It falls as volatility rises, and a
  basket bootstrap moves it by a median band of 36.8 points. The page and the demo must present it
  that way.
- **Mock lenses beside the real one.** Risk Overview and Composite show the TDA page's regime-shift
  score in place of the prototype's fixed 84 (C-FR-24, ADR 10 amendment), but the stress and ML
  scores they combine it with are still fixed. Four of the six mock pages do not say they are mock.
- **40 names.** The basket is capped until C4's limit is raised. That would also need a migration
  of `tda_analysis_basket_size` and a new ADR.
- **Shared sessions.** C4 uses only the sessions every instrument has, so one name with a short
  history shortens the analysis for the whole basket. The coverage report guards against this on
  DEV, and TEST waits for its own report.
- **Single precision.** giotto-ph computes in single precision, so persistence pairs are exact
  only to about 1e-6.
- **Timings from outside.** The C23 latencies include the network between a laptop and the lab
  PC. The risk live check measures from the lab PC on every deploy.
- **C22.** The planted-fault rules are proved in CI only on the generated dataset. The comparison
  with a stored run waits for Ali's DEV and TEST runs, and the real-data test is local only.

## 14. Tables 12 and 25 rows

Lane C rows, from the merged pull requests (to be confirmed by Ali before submission):

| Member | Area | Responsibility | Pull requests |
|---|---|---|---|
| Hamza | Decisions | ADR 07 (TDA basket and score), ADR 10 (scope cut), the ADR 06 amendment, the chapter outline | #229 |
| Hamza | Risk service | The image with the TDA library, `risk_db` with its migration and ERD, the TDA job and submit, the read API and role matrix, transitions and event contracts | #231, #235, #240, #242, #244 |
| Hamza | TDA maths | Distance, Rips persistence, Betti curves, landscapes, score and transitions in `qs_risk/domain/tda` | #233 |
| Hamza | TDA page | The TDA Analysis page on the risk API; Lane C's step in the DEV Playwright gate | #248, #250 |
| Hamza | Quality and evidence | The risk live check; the DEV coverage report (D1); the validation study (C16); the planted-fault dataset and comparison (C22); the performance study (C23) | #238, #246, #252, #254, #256 |
| Hamza | Lane delivery | `develop` brought into the lane, and the lane PRs into `develop` | #228; #230, #232, #234, #236, #239, #241, #243, #245, #247, #249, #251, #253, #255, #257 |
| Ali | K6 | Metrics library with VaR and CVaR; run metrics in trading | #145, #147 |
| Ali | K5 | Calibration library (GBM, OU, Merton) and the recovery study | #154 |
| Ali | Risk service base | Service scaffold (K2) that generated the risk service; risk service client and Lane C support in deploy | #74, #226 |

## 15. Tool use disclosure

**Tool.** Claude Code, Anthropic's coding assistant, used in VS Code as an assistant for Lane C.

**Hamza's work: the design.** Hamza designed Lane C and wrote its specification, the Lane C handoff pack:
- the implementation plan and the order of its tasks;
- the decisions recorded in ADR 07 and ADR 10, and the ADR 06 amendment. These cover the basket, the distance, the persistence and landscape settings, the score and transition rules, the chunked correlation fetch and the failure handling;
- the task prompts, with each task's steps, its done-check and the tests it must have;
- the map from each requirement to its proof;
- the page rules, and the data and operations steps.

**The assistant's work: implementing the specification.** Hamza gave it one task at a time, with that task's prompt. For each task it:
- assisted with the code to the specification;
- assisted with the tests the prompt named;
- ran the project's check scripts locally;
- reviewed the commit messages and pull-request descriptions;
- drafted this chapter and the report assembly from the evidence.

When the repository contradicted the specification, it stopped and reported this, and Hamza decided.

It made two small additions of its own, both stated in this chapter:
- the database rule that a score row holds a score or a reason (`score IS NOT NULL` in the score check);
- the score's two-value minimum history (ADR 07 D6 amendment).

**The assistant's fixes on top of the specification.** At the end it reviewed the whole lane against the plan. The review found three faults, which it fixed in #262:
- a resumed analysis now fails if the market's data changed between attempts;
- a range shorter than one window now fails with a reason instead of succeeding with nothing stored;
- the last-attempt failure path now has a test.

ADR 07 records two amendments: one for these failure rules, and one stating a minimum-history rule the score's code already had.

**What it never did:**
- It never saw a password or a secret. Hamza typed every password into his own terminal, and the encrypted secrets were never opened.
- It never committed, pushed, merged or promoted without Hamza's explicit approval.
- It did not write any of the figures in this chapter. Every one comes from a test, a Jenkins build log, a study report or a reading from DEV that Hamza ran himself, and any number that wasn't available was marked as a gap rather than guessed.

**How its output was checked:**
- **Tests:** every change passed the lane's local checks (ruff, mypy, pytest with the 95% coverage gate on `domain/`), the Jenkins pull-request build, and the `develop` build's DEV gate. That gate is the smoke test, the Playwright gate including the TDA page, and the risk live check, and it ends in `quantsim/dev-verified`.
- **The maths:**
  - property tests with 200 examples each;
  - shapes with known answers: `test_a_circle_has_one_long_h1_bar`;
  - the stability bound: `test_bottleneck_distance_is_at_most_the_perturbation`;
  - the validation study (section 9).
- **The plan:** each pull request stated its task's done-check from the plan and the evidence for it, and Hamza approved every merge.

## References

- U. Bauer, "Ripser: efficient computation of Vietoris–Rips persistence barcodes", *Journal of
  Applied and Computational Topology* 5 (2021) 391–423.
- P. Bubenik, "Statistical topological data analysis using persistence landscapes", *Journal of
  Machine Learning Research* 16 (2015) 77–102.
- D. Cohen-Steiner, H. Edelsbrunner and J. Harer, "Stability of persistence diagrams", *Discrete
  and Computational Geometry* 37 (2007) 103–120.
- M. Gidea and Y. Katz, "Topological data analysis of financial time series: Landscapes of
  crashes", *Physica A* 491 (2018) 820–834.
- H. R. Künsch, "The jackknife and the bootstrap for general stationary observations", *Annals of
  Statistics* 17 (1989) 1217–1241.
- R. N. Mantegna, "Hierarchical structure in financial markets", *European Physical Journal B* 11
  (1999) 193–197.
- J. B. Pérez, S. Hauke, U. Lupo, M. Caorsi and A. Dassatti, "giotto-ph: a Python library for
  high-performance computation of persistent homology of Vietoris–Rips filtrations", arXiv
  2107.05412 (2021).
- B. Phipson and G. K. Smyth, "Permutation p-values should never be zero", *Statistical
  Applications in Genetics and Molecular Biology* 9 (2010) article 39.
- The K5 references are in `docs/report/k5-maths.md`.

## Gaps to fill

Every `<needs: ...>` above, in one list:

1. **C-FR-18 and section 10:** `docs/report/data-coverage-test.md`, from Ali's
   `coverage_report.py --env test` run.
2. **C-FR-20 and section 10:** `contracts/fixtures/c22/expected-report.json`, from Ali's DEV run.
3. **C-FR-20 and section 10:** Ali's TEST run id, its date and the comparison's "0 differences".
4. **C-FR-21 and section 11:** the lab PC's CPU, cores, RAM and OS. Then
   `python -m studies.performance --render-only` rewrites the host line with no new measurement.
