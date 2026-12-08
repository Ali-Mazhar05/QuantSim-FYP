# ADR 07: TDA basket and score

Status: Accepted. Date: 2026-12-02. Owner: Lane C. Consumers: the risk service and the TDA Analysis page (Lane C). No other lane reads the results in Iteration 2.

## Context

The risk service turns rolling correlations between instruments into a topological risk score and regime transitions. The correlations come from the market service's `POST /api/market/correlations` (contract C4, Lane B). The Lane C guide and the Iteration 2 plan ask for some things that the code on `develop` does not allow, or that the design does not need:

- **Basket and batching.** The guide asks for 8 to 250 instruments and one batched correlation call. `services/market/src/qs_market/correlation.py` allows at most 40 instruments (`MAX_INSTRUMENTS`), 250 windows (`MAX_WINDOWS`) and 20,000,000 units of work (`MAX_WORK`) per call. Work is the shared sessions in each window times the pairs `n(n + 1)/2`, added up over the windows. It runs in plain Python, inside the request. The 40 names from 2015 to 2026, with 60-session windows every 5 sessions, need about 570 windows, so one call cannot return them all.
- **Roles.** The guide gives starting an analysis to the "Quant" role. In `libs/qs_template/src/qs_template/auth.py`, `Capability.RUN_TDA` is held by analyst, quant and admin.
- **Libraries.** The guide lists giotto-ph, persim and numba.

K1 is the job queue (`qs_template.jobs`) and K3 is the service client (`qs_template.service_client`).

## Decision

### D1 · Basket

8 to 40 instruments, checked by the API (422) and the database
(`tda_analysis_basket_size`). The reason is C4's `MAX_INSTRUMENTS = 40`, and a correlation
matrix cannot be split. 250 is the design limit for when C4 is raised.

### D2 · Correlation input and batching

C4 rolling windows: Pearson on adjusted log returns,
`min_observations` 20 (C4's default), defaults `window_length` 60 and `step` 5, sent as
`instrument_ids`. C4 allows at most 250 windows and 20,000,000 units of work per call, and its
work runs in plain Python: 20,000,000 units take about a minute and block market's event loop
for every lane. So the adapter fetches in **small** chunks, and its client waits long enough:

```
client  = ServiceClient(url, caller="risk", tokens=..., timeout_seconds=90)   # K3 default is 10 s
pairs   = n * (n + 1) // 2
target  = max(1, min(200, 4_000_000 // (window_length * pairs)))   # windows per chunk: 81 at 40 names, 60/5
span    = ceil(((target - 1) * step + window_length) * 1.5)        # calendar days per chunk
cursor  = analysis.start; windows = []; doublings = 0
loop:
    chunk_end = min(analysis.end, cursor + span days)
    answer = POST rolling {length, step, start: cursor, end: chunk_end}
        on 422 titled "Request too large": span = floor(span * 0.75) and retry;
            after 5 such retries raise PermanentCorrelationError("C4 refused every chunk size")
    new = answer.windows
    if windows and new and new[0].start == windows[-1].start:
        if new[0].fingerprint != windows[-1].fingerprint:
            raise CorrelationChanged()          # transient: market data changed mid-fetch; K1 retries
        new = new[1:]
    windows += new
    if chunk_end == analysis.end: stop
    if not new:
        doublings += 1
        if doublings > 6: raise PermanentCorrelationError("no windows: a long gap in shared sessions")
        span = span * 2; continue from the same cursor
    doublings = 0
    cursor = windows[-1].start
```

Restarting at the start date of the last window received is exact. That date is a shared
session (whether a date is shared does not depend on the requested range), and C4 builds the
grid from the shared sessions in the range, so every chunk lands on the same grid as one
unlimited call would. The repeated window has the identical fingerprint. For 40 names at 60/5,
a chunk is about 80 windows (about 8 s of market work), so about 7 calls. This also keeps every
call well under the Cloudflare tunnel's 100 s cut-off, which the study scripts go through.

C4 uses only the sessions every instrument has. A name with no returns at all inside one chunk
fails the analysis ("Instruments without returns"), where one unlimited call would only have
given fewer windows. This cannot happen once the
data coverage report (task D1) shows ≥ 98% for every name.

The C4 `unavailable` list holds `(row, column, reason)` entries. The reason of a symbol `s` is
that of the entry `(s, s)` when present, otherwise of the first entry naming `s`.

### D3 · Cleaning and distance

Convert each cell with `float()`, with `null` → undefined. While
any cell is undefined, drop the asset with the most undefined cells (ties: the symbol that
sorts first), and record `{symbol, reason}`, where the reason is C4's (`constant_series` or
`insufficient_observations`). If fewer than 8 assets remain, the window is skipped with
the reason `"<k> assets with a defined correlation, at least 8 needed"`. Distance:
`D = sqrt(max(0, 2 * (1 - rho)))`, then `D = (D + D.T) / 2` and `fill_diagonal(D, 0)`. Values lie in [0, 2].

Reason: a missing correlation has no distance, so the asset is left out and recorded rather than given an invented value (C-FR-07). `sqrt(2 * (1 - rho))` is the Euclidean distance between standardised return series, so it is a valid distance; the `max`, the averaging and the zero diagonal only remove rounding errors.

### D4 · Persistence

`gph.ripser_parallel(D, metric="precomputed", maxdim=1, n_threads=1)`.
This uses the Vietoris–Rips filtration with the diameter convention: a simplex enters at its
longest edge. Keep only finite pairs with `death > birth`, and sort them by (birth, death). The
one infinite H0 bar is **not stored as a pair**; it is reported as `h0_essential = 1` and
counted in β0. Library: `giotto-ph` (a cp312 manylinux x86-64 wheel exists). `persim` is
used only in tests (bottleneck distance). `numba` is not used: nothing in the pipeline needs
it, and C-NFR-13 is met by the libraries actually used. This is a change from the
guide's list.

### D5 · Grid, Betti, landscapes, norms

`GRID = numpy.linspace(0.0, 2.0, 200)`.
`beta_k(e) = #{(b, d) : b <= e < d}` over the finite pairs, plus 1 for H0 (the essential bar).
Landscapes are built from H1 only, for k = 1..5:
`lambda_k(t) = k-th largest of max(0, min(t - b, d - t))`, zero when there are fewer than k pairs.
`L1 = sum_k trapz(lambda_k, GRID)` and `L2 = sqrt(sum_k trapz(lambda_k**2, GRID))`, using
`numpy.trapezoid`.

Reason: the grid covers every possible distance, because D lies in [0, 2]. Our own NumPy code gives exact control of the grid and of k, with one less runtime dependency.

### D6 · Score

The trailing period is the `M = ceil(252 / step)` windows before the current one
(51 at step 5, 26 at step 10, 252 at step 1), not counting the current one, so it covers 252
sessions. Take the L1 values of the non-skipped windows among them. The score is null with
`"insufficient history"` when fewer than M earlier windows exist, or fewer than `min(30, M)` of
them are non-skipped. Use the sample standard deviation (`ddof=1`).
If it is below 1e-12, the score is null with `"no variation in the trailing windows"`.
Otherwise `z = (L1 - mean) / sd`, clipped to [-50, 50], and `score = 100 / (1 + exp(-z))`. A
skipped window's score is null with the window's skipped reason. Display levels use the
frontend's `scoreToLevel` bands: ≥ 85 SEVERE, ≥ 70 HIGH, ≥ 50 ELEVATED, ≥ 30 MODERATE, else
LOW. The plan's "fewer than 30 prior windows" (its decision D11) is the second condition above.

Reason: windows are the unit the score is computed on, so 252 sessions of history become `ceil(252 / step)` windows. A null with a reason is never mistaken for a low score (C-FR-13), and clipping z avoids overflow (C-NFR-02).

**Amendment (Lane C), 2026-12-05.** The second condition is fewer than `max(2, min(30, M))` non-skipped earlier windows, as the code has always had it: the sample standard deviation needs two values. This only matters at a step of 252 or more, where M is 1 and every score is therefore null with `"insufficient history"`.

### D7 · Transition

For each non-skipped window whose previous window is also non-skipped:
`d = sqrt(sum_k trapz((lambda_k - lambda_k_prev)**2, GRID))`. The threshold is
`mean + 2 * sd(ddof=1)` of the previous 52 distances, and null until 52 earlier distances
exist (so there are never any flags in the first 52 windows). `flagged = d > threshold`. A
window without a distance has no `regime_transition` row.

Reason: this is the mean plus two standard deviations rule of C-FR-14. The threshold uses only earlier distances, so a window is never compared with a threshold it helped to set.

### D11 · Filtration scale ε and the regime-shift score (pre-registered, Lane C, 2026-12-08)

Written before any result at a scale ε was computed (C-FR-24, DL-055). Nothing below is stored: the service computes it on read from the stored H1 diagrams, so the stored rows of D4 to D7 do not change and `TDA_CODE_VERSION` stays.

**Truncation.** The user picks one scale ε in [0, 2] for a whole analysis. Persistent homology is that of the Rips filtration stopped at ε (Ripser's `thresh`), which equals the stored diagram cut at ε: a pair `(b, d)` with `b > ε` is dropped, and a pair with `b <= ε` becomes `(b, min(d, ε))`. A loop still alive at ε never dies in the stopped filtration; its death is taken as ε, the largest filtration value, for the landscape. At ε = 2 nothing changes, because every distance is at most 2. The landscape at ε, its norms, the complexity score and the transitions are then exactly D5, D6 and D7 applied to the cut diagrams.

**Default ε.** For each analysed window with at least one H1 pair, take the birth of its most persistent pair (largest `d - b`, the first on a tie). The analysis's default ε is the median of these births, and 2.0 if no window has a pair. This looks ahead: the windows at the start of an analysis share an ε set partly by later windows. The study therefore reports every result at the default ε and at ε = 2, which looks at nothing outside its window.

**Scores at ε.** The L1 score of D6, computed at ε, is shown as **topological complexity**. The validation study (C-FR-17) found that higher values go with *lower* volatility over the next 20 sessions, so its display level is inverted: `level(100 - score)`. The **regime-shift score** is new. For window i with a D7 distance `d_i` at ε, take the distances of the `M = ceil(252 / step)` windows before it. The null rules of D6 apply to them, with "non-skipped" read as "has a distance". Then `z = (d_i - mean) / sd(ddof=1)`, clipped to [-50, 50], and `score = 100 / (1 + exp(-z))`, with the D6 bands. The flags are D7's at ε. The regime-shift score is the page's headline TDA score.

**Pre-registered test** (C-FR-17's study, the 40-name basket, 60 / 5, 2015 to 2026). It runs at the default ε and at ε = 2, and reports both whatever they show; no other ε enters the report.
1. Primary: the Spearman partial correlation between the regime-shift score and the next 20 sessions' realised volatility of the equal-weight basket, controlling for the last 20 sessions' volatility, with a moving-block bootstrap 95% interval (blocks of 20, 2,000 resamples). It **supports** the score as a risk signal if the interval lies above zero, **contradicts** it if it lies below, and is **inconclusive** otherwise.
2. Secondary: the event study of the C-FR-17 report for the regime-shift score, with each scorable stress period's mean percentile among runs of the same length. It is reported, not scored.
3. The page labels any ε other than the default and 2 as exploratory: an ε chosen until a flag appears is not a result.

Reason: a user-chosen ε has to reach the homology, the landscape and the score, or the slider decides nothing. Cutting the stored diagram is exact and costs milliseconds for a whole analysis, so no DEV load or migration is needed. The test is fixed before the data is seen because a parameter tuned on the data can show almost anything.

### D8 · Roles

Starting an analysis needs `Capability.RUN_TDA` (analyst, quant, admin).
Reading needs any signed-in role (`Depends(auth.principal)`). The page opens for every role,
and the start control is hidden from viewers.

Reason: `RUN_TDA` is the platform's existing rule for this action, so there is no second rule.

### D9 · Versions and fingerprints

`TDA_CODE_VERSION = "1"` in `domain/tda/__init__.py`
(raise it whenever a formula changes). `qs_quant_version =
importlib.metadata.version("qs-quant")`. Each window stores C4's `fingerprint` as
`source_fingerprint`.

Reason: a stored result can be traced to the code and the input that produced it (C-NFR-09).

### D10 · Failures

A 404 from C4 (unknown instrument), any 422 that is not "Request too large"
(including "Instruments without returns"), and `PermanentCorrelationError` are permanent: mark
the analysis failed with the C4 detail and return without raising. `upstream-down` or
`circuit-open` (503), a timeout and `CorrelationChanged` are transient: raise, so K1 retries
(up to `job_max_attempts`, 3; inside each attempt K3 also retries the keyed POST). If
`job.attempt >= settings.job_max_attempts`, first mark the analysis failed with
`"market unavailable after <n> attempts: <detail>"`. A worker that dies on its last attempt is
handled by the read side: an analysis that is `queued` or `running` while its K1 job is
`failed` is reported as failed with the job's error, and the GET corrects the row in the same
request.

Reason: a permanent error would fail again on every retry, while a transient one may clear. Either way the user sees why the analysis failed (C-NFR-11).

**Amendment (Lane C), 2026-12-05.** Two more failures are permanent. A range that holds no window, because the instruments share fewer sessions in it than the window length, fails with `"no correlation windows: ..."` instead of succeeding with nothing stored. A resumed analysis whose stored windows differ from the windows fetched again, in their dates or C4 fingerprint (D9), fails with `"the market's correlations changed after <n> windows were stored ..."`; finishing it would mix two versions of the market's data in one analysis. Any other error on the last attempt fails the analysis with `"failed after <n> attempts: <error>"`.

## Consequences

- An analysis covers at most 40 instruments until C4's limit is raised. Raising the limit also needs a change to the API check, a migration for `tda_analysis_basket_size` and an update to this record.
- A long analysis makes several small market calls instead of one large one, so it does not hold up the market service for the other lanes for long at a time.
- C4 uses only the sessions that every instrument has, so one name with a short history shortens the analysis for the whole basket. Price coverage has to be checked first (C-FR-18).
- With the default step of 5, the first 51 windows have no score. At any step, the first 52 windows are never flagged.
- A formula change needs a new `TDA_CODE_VERSION`. Stored results keep the version that produced them.

This design differs from the Lane C guide and the Iteration 2 plan as follows (decision D12):

| Guide or plan | This design | Why |
|---|---|---|
| Basket 8–250 (C-FR-11, C-NFR-10); plan test 251 → 422 | 8–40; test 41 → 422 | C4 limit (D1) |
| "One batched call" (C-FR-12) | chunked calls (D2) | C4 limits and market's response time |
| POST role "Quant" | `RUN_TDA` (analyst and up) | the platform's capability map |
| giotto-ph, persim **and numba** (C-NFR-13) | giotto-ph; persim in tests; no numba | nothing needs numba (D4) |
| Landscapes with persim (plan I2-51) | own NumPy code, tested against a slow reference | exact control of the grid and k; one less runtime dependency |
| "252 sessions" of history | `ceil(252 / step)` windows, at least `min(30, M)` non-skipped | windows are the unit the score is computed on |
| Event `tda.window.scored` (plan) | `tda.completed` per analysis and `regime.transition` per flag | nothing consumes per-window events; fewer outbox rows |
| Problem `basket_too_small` (plan) | `urn:quantsim:problem:invalid-tda-request` with a detail per rule | one problem type per endpoint, as the other services do |
| `instrument_ref` in `risk_db` (guide) | not created; symbols are stored from C4 | C4 returns symbols with every window |
| Stage 1 shows returns from M1 (plan I2-56) | basket and dropped assets only | returns are not part of the stored analysis (C-FR-16: every number from a stored row) |
| Notebooks (guide) | scripts under `services/risk/studies/` writing Markdown | they run in CI |
| Accounts created through the admin API (C-FR-19) | seeded by the platform on every deploy | passwords live only in encrypted secrets |
| Import-linter rule (C-NFR-07) | `test_package.py`-style import tests in CI | same rule, already in place |
