# Performance study (C23)

Every performance claim of the project, measured on DEV through the gateway with `services/risk/studies/performance.py` (C-FR-21, C-NFR-14).

- **Date:** 2026-12-05, from 09:05 to 09:11 UTC.
- **Build:** DEV, Jenkins build 153 of `develop`; deployed content hashes risk `6fb278ac4374`, simulation `d8cbe4fac64b`, trading `1d641b15c4e0`.
- **Host:** pending, pending cores, pending RAM, pending. The lab PC is shared, and every service, its database and Jenkins run on it.
- **Client:** a laptop outside the lab network, reaching DEV through the Cloudflare tunnel.

| Claim | Target | n | p50 | p95 | 95% CI of the p95 | Result |
|---|---|---|---|---|---|---|
| Gateway round trip (`GET /api/risk/health`) | none (the floor) | 30 | 64 ms | 78 ms | 71 ms to 93 ms | reference |
| Trading projection reads (A-NFR-03) | p95 < 2 s | 30 | 73 ms | 304 ms | 292 ms to 325 ms | pass |
| Engine, momentum 40 x 252, submit to success (A-NFR-01) | < 60 s | 30 | 3.6 s | 4.7 s | 4.6 s to 4.7 s | pass |
| Monte Carlo 10,000 x 252, 5 names, submit to completed (B-NFR-03) | completes; measured | 30 | 2.7 s | 2.7 s | 2.7 s to 3.7 s | measured |
| TDA 40 names, 60/5, submit to succeeded (C-NFR-05) | < 5 min | 10 | 13.3 s | 14.4 s | 13.3 s to 14.4 s | pass |
| TDA artifact reads (C-NFR-06) | p95 < 800 ms | 30 | 71 ms | 307 ms | 79 ms to 311 ms | pass |
| TDA score reads (C-NFR-06) | p95 < 2 s | 30 | 77 ms | 230 ms | 83 ms to 313 ms | pass |
| TDA submit, 202 (C-NFR-06) | p95 < 800 ms | 30 | 68 ms | 71 ms | 70 ms to 72 ms | pass |
| Trading run submit, 202 (A-NFR-02) | p95 < 800 ms | 30 | 72 ms | 110 ms | 95 ms to 140 ms | pass |

## What the numbers say

- The median API latencies (68 ms to 77 ms) are close to the median round trip (64 ms), so most of each is the network between the client and the lab PC; what is left for the service is about 4 ms to 13 ms at the median.
- Run durations are seen by polling every 1 s, so each is an upper bound, late by up to 1 s. For runs of a few seconds that is a coarse resolution. Every timed run is still far under its target.
- The Monte Carlo run is stored as quantiles: above 252,000 values per instrument the simulation service keeps the seed and the per-step quantiles and regenerates paths on demand (Lane B, `docs/report/lane-b.md`). It writes no path values, which is why it is far faster than the 1,000 x 252 demo run that stores every value.
- With n = 10, the nearest-rank p95 is the largest value, and its interval is narrow only because the runs varied little.

## How it was measured

- Each claim was measured one call or run after another, never two at once, in the order of the table. Submits come last because they queue work that is not waited for.
- A latency is the time of one HTTP call at the client. A run's duration is from just before the submit to the first poll that saw it finish.
- p50 and p95 are nearest-rank, as in the live checks.
- The interval is a percentile bootstrap of the p95, with 2,000 resamples seeded with 20262. A claim passes when its p95 is under its target.
- Every call crosses the network between the client and the lab PC, which the live checks on the host do not. The first row is that floor: it is part of every latency in the table.

## Spread and notes

- **Gateway round trip (`GET /api/risk/health`):** min 60 ms, max 93 ms.
- **Trading projection reads (A-NFR-03):** min 65 ms, max 325 ms; the p95 is 15% of the target; spread over /fills, /value-series, /state, /metrics, /events of a finished buy_and_hold run.
- **Engine, momentum 40 x 252, submit to success (A-NFR-01):** min 3.6 s, max 4.7 s; the p95 is 8% of the target; each run on a new portfolio of the benchmark environment.
- **Monte Carlo 10,000 x 252, 5 names, submit to completed (B-NFR-03):** min 2.5 s, max 3.7 s; GBM over AAPL, MSFT, NVDA, AMZN, GOOGL, seeds 20262 to 20291, storage mode quantiles.
- **TDA 40 names, 60/5, submit to succeeded (C-NFR-05):** min 13.2 s, max 14.4 s; the p95 is 5% of the target; 566 windows per analysis; 10 repetitions.
- **TDA artifact reads (C-NFR-06):** min 63 ms, max 311 ms; the p95 is 38% of the target; cycling distance, diagram, betti, landscape of the last analysed window.
- **TDA score reads (C-NFR-06):** min 72 ms, max 313 ms; the p95 is 11% of the target; the scores of one analysis of 566 windows.
- **TDA submit, 202 (C-NFR-06):** min 64 ms, max 72 ms; the p95 is 9% of the target; 40 names over their last 120 sessions (2026-01-02 to 2026-06-25); the analyses are left to the worker.
- **Trading run submit, 202 (A-NFR-02):** min 64 ms, max 140 ms; the p95 is 14% of the target; on the live check's reused load portfolios; the runs are left to the worker.

## Not measured

Every claim in the table was measured, with no failed call or run.

## Reproduce

```bash
cd services/risk
QS_USERNAME=<admin> QS_PASSWORD=... uv run --frozen python -m studies.performance \
    --base-url <apiBaseUrl> --build <build> --cpu "<CPU>" --cores <n> --ram "<RAM>" --os "<OS>"
```

`--render-only` writes this page again from the saved samples without calling DEV.
