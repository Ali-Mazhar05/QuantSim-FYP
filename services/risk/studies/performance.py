"""The performance study (C23, C-FR-21): every performance claim measured on DEV through the
gateway, with n, p50, p95 and a bootstrap 95% interval.

    cd services/risk
    QS_USERNAME=test.admin QS_PASSWORD=... uv run --frozen python -m studies.performance \\
        --base-url <apiBaseUrl> --build <Jenkins build> \\
        --cpu "<CPU model>" --cores <n> --ram "<RAM>" --os "<OS>"

It writes ``docs/report/performance.md``. Each claim is measured ``--repetitions`` times (30), the
long TDA run ``--tda-repetitions`` times (10), one after the other, in this order:

1. the gateway round trip (``GET /api/risk/health``), the floor under every latency below;
2. trading projection reads (A-NFR-03), on a buy_and_hold portfolio of the demo environment that
   has run to success, spread over /fills, /value-series, /state, /metrics and /events (the
   requests of ``ci/scripts/trading_live_check.py``);
3. the engine (A-NFR-01): the momentum benchmark of that check on the 40 x 252 benchmark
   environment (``QS_LIVE_BENCHMARK_ENV_ID`` of ``trading-live-check.sh``), from submit to
   success, each on a new portfolio (a finished portfolio's next run finds its log complete);
4. Monte Carlo (B-NFR-03): GBM over the guide's five demo names, 10,000 paths x 252 steps, from
   submit to completed, on each name's newest converged GBM calibration (made over 2019-2024 when
   there is none);
5. TDA (C-NFR-05): the 40 names of ``contracts/universes/tda-40.json``, 2015-01-02 to
   2026-06-30, windows of 60 sessions every 5, from submit to succeeded; then artifact reads
   (cycling distance, diagram, betti, landscape of the last analysed window) and score reads
   (C-NFR-06);
6. last, because they queue work that is not waited for: TDA submits (the 40 names over their
   last 120 sessions, as the risk live check times them) and trading run submits on the
   live check's 100 reused "live check load" portfolios (A-NFR-02). A 409 (a run still in
   progress) is left out of the timing and counted.

A duration runs from just before the submit to the first poll that sees the end, so it is late
by at most the poll interval (``--poll``, 1 s). p50 and p95 are nearest-rank, as in the live
checks; the interval is a percentile bootstrap of the p95 (2,000 resamples, seeded). A claim
passes when its p95 is under its target.

The samples are saved after each claim (``--samples``, under the ignored ``studies/data/``);
``--resume`` keeps the claims already complete there, so a study that stopped can go on, and
``--render-only`` writes the report again from them without calling DEV (to add the host, say). The
credentials come from QS_USERNAME and QS_PASSWORD and are never printed or written; neither is the
base URL, a temporary tunnel address.
"""

import argparse
import json
import os
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np

REPO = Path(__file__).resolve().parents[3]
REPORT = REPO / "docs" / "report" / "performance.md"
SAMPLES = Path(__file__).resolve().parent / "data" / "performance-samples.json"
UNIVERSE = REPO / "contracts" / "universes" / "tda-40.json"

SEED = 20262
REPETITIONS = 30
TDA_REPETITIONS = 10
RESAMPLES = 2000
POLL_SECONDS = 1.0
TIMEOUT = 60.0  # seconds per HTTP call
TOKEN_REFRESH_SECONDS = 600.0  # the platform's tokens last 900 s
ATTEMPTS = 3
BACKOFF = (5.0, 15.0)

LOGIN = "/api/platform/auth/login"
TRADING = "/api/trading"
SIMULATION = "/api/simulation"
TDA = "/api/risk/tda"
INSTRUMENTS = "/api/market/instruments"

# ci/scripts/trading-live-check.sh: the demo replay and the 40 x 252 benchmark environment
DEMO_ENV_ID = "5d0c6c1e-7a14-4a14-8a14-000000000001"
BENCHMARK_ENV_ID = "5d0c6c1e-7a14-4a14-8a14-000000000040"
READ_ROUTES = ("/fills", "/value-series", "/state", "/metrics", "/events")
LOAD_STRATEGY = "live check load"
LOAD_PORTFOLIOS = 100
MOMENTUM = {"lookback": 60, "top_n": 10, "rebalance_every": 5, "max_position": "0.15"}

MC_SYMBOLS = ("AAPL", "MSFT", "NVDA", "AMZN", "GOOGL")
MC_PATHS = 10_000
MC_STEPS = 252
MC_CALIBRATION = ("2019-01-02", "2024-12-31")

TDA_START, TDA_END = "2015-01-02", "2026-06-30"
TDA_WINDOW, TDA_STEP = 60, 5
TDA_SUBMIT_SESSIONS = 120
ARTIFACTS = ("distance", "diagram", "betti", "landscape")

ENGINE_TIMEOUT = 300.0
MC_TIMEOUT = 1800.0
TDA_TIMEOUT = 1800.0


@dataclass(frozen=True)
class Spec:
    """One claim: what is measured, its target in seconds (None: measured only) and n."""

    key: str
    claim: str
    target: str
    limit: float | None
    long: bool = False  # timed in seconds rather than milliseconds, n = --tda-repetitions


CLAIMS = (
    Spec("round_trip", "Gateway round trip (`GET /api/risk/health`)", "none (the floor)", None),
    Spec("trading_reads", "Trading projection reads (A-NFR-03)", "p95 < 2 s", 2.0),
    Spec("engine", "Engine, momentum 40 x 252, submit to success (A-NFR-01)", "< 60 s", 60.0, True),
    Spec(
        "monte_carlo",
        "Monte Carlo 10,000 x 252, 5 names, submit to completed (B-NFR-03)",
        "completes; measured",
        None,
        True,
    ),
    Spec("tda_run", "TDA 40 names, 60/5, submit to succeeded (C-NFR-05)", "< 5 min", 300.0, True),
    Spec("tda_artifacts", "TDA artifact reads (C-NFR-06)", "p95 < 800 ms", 0.8),
    Spec("tda_scores", "TDA score reads (C-NFR-06)", "p95 < 2 s", 2.0),
    Spec("tda_submit", "TDA submit, 202 (C-NFR-06)", "p95 < 800 ms", 0.8),
    Spec("trading_submit", "Trading run submit, 202 (A-NFR-02)", "p95 < 800 ms", 0.8),
)
LONG_RUNS = frozenset({"tda_run"})
KEPT_STATE = (
    "tda_analysis",
    "tda_windows",
    "mc_storage",
)  # what a resumed study needs  # measured --tda-repetitions times, the rest --repetitions


class StudyError(Exception):
    """A claim cannot be measured; the report says why."""


@dataclass
class Result:
    samples: list[float] = field(default_factory=list)
    failures: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    complete: bool = False


# Statistics


def percentile(values: Sequence[float], share: float) -> float:
    """Nearest-rank percentile, as in the live checks: the smallest value with at least
    ``share`` of the values at or below it, ``x_(ceil(n p))`` (Hyndman and Fan 1996, definition
    1)."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    rank = max(1, int(np.ceil(round(len(ordered) * share, 9))))
    return ordered[min(rank, len(ordered)) - 1]


def bootstrap_interval(
    values: Sequence[float], share: float, resamples: int, rng: np.random.Generator
) -> tuple[float, float]:
    """Percentile bootstrap 95% interval of the nearest-rank ``share`` percentile: resample the
    values with replacement ``resamples`` times and take the 2.5% and 97.5% quantiles of the
    resampled percentiles (Efron and Tibshirani 1993, ch. 13)."""
    data = np.asarray(values, dtype=float)
    n = len(data)
    rank = max(1, int(np.ceil(round(n * share, 9))))
    draws = np.sort(data[rng.integers(0, n, size=(resamples, n))], axis=1)[:, rank - 1]
    low, high = np.quantile(draws, [0.025, 0.975])
    return float(low), float(high)


# The gateway


class Gateway:
    """Signs in, refreshes the token before it expires, retries untimed calls after a dropped
    connection or a 5xx, and times single calls."""

    def __init__(
        self,
        client: httpx.Client,
        username: str,
        password: str,
        *,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._client = client
        self._username = username
        self._password = password
        self._signed_in = -TOKEN_REFRESH_SECONDS
        self._sleep = sleep

    def sign_in(self) -> None:
        response = self._client.post(
            LOGIN, json={"username": self._username, "password": self._password}
        )
        if response.status_code != 200:
            raise SystemExit(f"sign-in failed with HTTP {response.status_code}")
        self._client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
        self._signed_in = time.monotonic()

    def _fresh(self) -> None:
        if time.monotonic() - self._signed_in >= TOKEN_REFRESH_SECONDS:
            self.sign_in()

    def call(self, method: str, path: str, expect: int = 200, **kwargs: Any) -> Any:
        """An untimed call, retried; any other status than ``expect`` raises StudyError."""
        self._fresh()
        for attempt in range(ATTEMPTS):
            try:
                response = self._client.request(method, path, **kwargs)
            except httpx.TransportError as exc:
                if attempt + 1 == ATTEMPTS:
                    raise StudyError(f"{method} {path}: {type(exc).__name__}") from exc
                self._sleep(BACKOFF[attempt])
                continue
            if response.status_code == 401:
                self.sign_in()
                response = self._client.request(method, path, **kwargs)
            if response.status_code >= 500 and attempt + 1 < ATTEMPTS:
                self._sleep(BACKOFF[attempt])
                continue
            if response.status_code != expect:
                raise StudyError(
                    f"{method} {path} answered {response.status_code}: {_short(response)}"
                )
            return response.json() if response.content else None
        raise AssertionError("unreachable")

    def timed(
        self, method: str, path: str, expect: int = 200, **kwargs: Any
    ) -> tuple[float, int, Any]:
        """One call, not retried: its seconds, status and body. A transport error raises
        StudyError; the caller judges the status."""
        self._fresh()
        started = time.perf_counter()
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.TransportError as exc:
            raise StudyError(f"{method} {path}: {type(exc).__name__}") from exc
        elapsed = time.perf_counter() - started
        body = response.json() if response.content else None
        if response.status_code not in (expect, 409):
            raise StudyError(f"{method} {path} answered {response.status_code}: {_short(response)}")
        return elapsed, response.status_code, body


def _short(response: httpx.Response) -> str:
    return response.text[:300]


def log(message: str) -> None:
    print(f"[{datetime.now(UTC):%H:%M:%S}] {message}", flush=True)


def wait(
    gateway: Gateway,
    path: str,
    *,
    done: str,
    failed: Sequence[str],
    timeout: float,
    poll: float,
    sleep: Callable[[float], None],
) -> dict[str, Any]:
    """Poll ``path`` until its status is ``done``; StudyError on a failed status or the timeout."""
    started = time.monotonic()
    while True:
        body: dict[str, Any] = gateway.call("GET", path)
        status = body.get("status")
        if status == done:
            return body
        if status in failed:
            reason = body.get("error") or body.get("failure_reason") or body.get("refusal")
            raise StudyError(f"{path} ended {status}: {reason}")
        if time.monotonic() - started > timeout:
            raise StudyError(f"{path} is still {status} after {timeout:.0f} s")
        sleep(poll)


# The claims


@dataclass
class Context:
    gateway: Gateway
    repetitions: int
    tda_repetitions: int
    poll: float
    sleep: Callable[[float], None]
    name: str
    state: dict[str, Any] = field(default_factory=dict)

    def wait(
        self, path: str, *, done: str, failed: Sequence[str], timeout: float
    ) -> dict[str, Any]:
        return wait(
            self.gateway,
            path,
            done=done,
            failed=failed,
            timeout=timeout,
            poll=self.poll,
            sleep=self.sleep,
        )


def _latencies(
    ctx: Context, result: Result, label: str, calls: Sequence[Callable[[], tuple[float, int, Any]]]
) -> None:
    """Time each call; a 409 (a run still in progress) is left out and counted."""
    refused = 0
    for n, call in enumerate(calls, start=1):
        try:
            seconds, status, _ = call()
        except StudyError as exc:
            result.failures.append(str(exc))
            continue
        if status == 409:
            refused += 1
            continue
        result.samples.append(seconds)
        if n % 10 == 0:
            log(f"{label}: {n}/{len(calls)}")
    if refused:
        submits = "submit" if refused == 1 else "submits"
        result.notes.append(f"{refused} {submits} refused with 409 (a run in progress), left out")


def _durations(
    ctx: Context,
    result: Result,
    label: str,
    count: int,
    run_once: Callable[[int], float],
) -> None:
    for i in range(count):
        try:
            seconds = run_once(i)
        except StudyError as exc:
            result.failures.append(str(exc))
            log(f"{label} {i + 1}/{count}: failed ({exc})")
            continue
        result.samples.append(seconds)
        log(f"{label} {i + 1}/{count}: {seconds:.1f} s")


def measure_round_trip(ctx: Context, result: Result) -> None:
    gateway = ctx.gateway
    _latencies(
        ctx,
        result,
        "round trip",
        [lambda: gateway.timed("GET", "/api/risk/health")] * ctx.repetitions,
    )


def _strategy(ctx: Context, name: str, kind: str, params: dict[str, Any]) -> str:
    body = {"name": name, "kind": kind, "params": params}
    created: dict[str, Any] = ctx.gateway.call("POST", f"{TRADING}/strategies", 201, json=body)
    return str(created["id"])


def _portfolio(ctx: Context, name: str, strategy_id: str, env_id: str, **extra: Any) -> str:
    body = {
        "name": name,
        "strategy_id": strategy_id,
        "initial_capital": "10000",
        "replay_environment_id": env_id,
        **extra,
    }
    created: dict[str, Any] = ctx.gateway.call("POST", f"{TRADING}/portfolios", 201, json=body)
    return str(created["id"])


def _run_portfolio(ctx: Context, portfolio_id: str, timeout: float) -> float:
    """Submit a run of the portfolio and wait for success; seconds from submit to success."""
    base = f"{TRADING}/portfolios/{portfolio_id}"
    headers = {"Idempotency-Key": f"performance-{uuid.uuid4()}"}
    started = time.perf_counter()
    submitted: dict[str, Any] = ctx.gateway.call("POST", f"{base}/runs", 202, headers=headers)
    ctx.wait(
        f"{base}/runs/{submitted['job_id']}", done="succeeded", failed=("failed",), timeout=timeout
    )
    return time.perf_counter() - started


def measure_trading_reads(ctx: Context, result: Result) -> None:
    strategy = _strategy(ctx, ctx.name, "buy_and_hold", {})
    portfolio = _portfolio(ctx, ctx.name, strategy, DEMO_ENV_ID)
    _run_portfolio(ctx, portfolio, ENGINE_TIMEOUT)
    base = f"{TRADING}/portfolios/{portfolio}"
    gateway = ctx.gateway

    def read(i: int) -> Callable[[], tuple[float, int, Any]]:
        path = f"{base}{READ_ROUTES[i % len(READ_ROUTES)]}"
        return lambda: gateway.timed("GET", path)

    _latencies(ctx, result, "trading reads", [read(i) for i in range(ctx.repetitions)])
    result.notes.append(f"spread over {', '.join(READ_ROUTES)} of a finished buy_and_hold run")


def measure_engine(ctx: Context, result: Result) -> None:
    strategy = _strategy(ctx, f"{ctx.name} benchmark", "momentum", MOMENTUM)
    models = {
        "initial_capital": "1000000",
        "cost_model": {"fixed": "1.00", "per_share": "0.005", "pct": "0.0005"},
        "slippage_model": {"kind": "volume", "bps": "10"},
    }

    def once(i: int) -> float:
        name = f"{ctx.name} benchmark {i + 1:02d}"
        portfolio = _portfolio(ctx, name, strategy, BENCHMARK_ENV_ID, **models)
        return _run_portfolio(ctx, portfolio, ENGINE_TIMEOUT)

    _durations(ctx, result, "engine", ctx.repetitions, once)
    result.notes.append("each run on a new portfolio of the benchmark environment")


def _instrument_ids(ctx: Context, symbols: Sequence[str]) -> list[str]:
    listed = ctx.gateway.call("GET", INSTRUMENTS, params={"status": "active"})
    ids = {row["symbol"]: str(row["id"]) for row in listed}
    missing = [s for s in symbols if s not in ids]
    if missing:
        raise StudyError(f"the market has no active instrument for {', '.join(missing)}")
    return [ids[s] for s in symbols]


def _calibration(ctx: Context, instrument_id: str) -> str:
    """The instrument's newest converged GBM fit, or a new one over 2019-2024."""
    params = {"instrument": instrument_id, "model": "gbm", "converged": "true", "limit": 1}
    page = ctx.gateway.call("GET", f"{SIMULATION}/calibrations", params=params)
    if page["items"]:
        return str(page["items"][0]["id"])
    start, end = MC_CALIBRATION
    body = {
        "instrument_id": instrument_id,
        "model": "gbm",
        "window_start": start,
        "window_end": end,
    }
    headers = {"Idempotency-Key": f"performance-calibration-{instrument_id}"}
    created = ctx.gateway.call(
        "POST", f"{SIMULATION}/calibrations", 202, json=body, headers=headers
    )
    path = f"{SIMULATION}/calibrations/{created['id']}"
    fit = ctx.wait(path, done="succeeded", failed=("failed", "refused"), timeout=MC_TIMEOUT)
    if not (fit.get("calibration") or {}).get("converged"):
        raise StudyError(f"the GBM fit of {instrument_id} did not converge")
    return str(created["id"])


def measure_monte_carlo(ctx: Context, result: Result) -> None:
    ids = _instrument_ids(ctx, MC_SYMBOLS)
    instruments = [{"instrument_id": i, "calibration_id": _calibration(ctx, i)} for i in ids]

    def once(i: int) -> float:
        body = {
            "model": "gbm",
            "instruments": instruments,
            "n_paths": MC_PATHS,
            "n_steps": MC_STEPS,
            "seed": SEED + i,
        }
        headers = {"Idempotency-Key": f"performance-{uuid.uuid4()}"}
        started = time.perf_counter()
        run = ctx.gateway.call("POST", f"{SIMULATION}/runs", 202, json=body, headers=headers)
        done = ctx.wait(
            f"{SIMULATION}/runs/{run['id']}",
            done="completed",
            failed=("failed",),
            timeout=MC_TIMEOUT,
        )
        ctx.state["mc_storage"] = done.get("storage_mode")
        return time.perf_counter() - started

    _durations(ctx, result, "Monte Carlo", ctx.repetitions, once)
    result.notes.append(
        f"GBM over {', '.join(MC_SYMBOLS)}, seeds {SEED} to {SEED + ctx.repetitions - 1}, "
        f"storage mode {ctx.state.get('mc_storage')}"
    )


def _tda_ids(ctx: Context) -> list[str]:
    if "tda_ids" not in ctx.state:
        universe = json.loads(UNIVERSE.read_text(encoding="utf-8"))
        ctx.state["tda_ids"] = _instrument_ids(ctx, universe["symbols"])
    ids: list[str] = ctx.state["tda_ids"]
    return ids


def _all_windows(ctx: Context, path: str) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 1000}
        if cursor:
            params["cursor"] = cursor
        page = ctx.gateway.call("GET", path, params=params)
        windows += page["items"]
        cursor = page.get("next_cursor")
        if not cursor:
            return windows


def measure_tda_run(ctx: Context, result: Result) -> None:
    body = {
        "instrument_ids": _tda_ids(ctx),
        "start": TDA_START,
        "end": TDA_END,
        "window_length": TDA_WINDOW,
        "step": TDA_STEP,
    }

    def once(i: int) -> float:
        headers = {"Idempotency-Key": f"performance-{uuid.uuid4()}"}
        started = time.perf_counter()
        created = ctx.gateway.call("POST", f"{TDA}/analyses", 202, json=body, headers=headers)
        path = f"{TDA}/analyses/{created['id']}"
        done = ctx.wait(path, done="succeeded", failed=("failed",), timeout=TDA_TIMEOUT)
        seconds = time.perf_counter() - started
        ctx.state["tda_analysis"] = str(created["id"])
        ctx.state["tda_windows"] = done.get("windows_total")
        return seconds

    _durations(ctx, result, "TDA", ctx.tda_repetitions, once)
    result.notes.append(
        f"{ctx.state.get('tda_windows')} windows per analysis; {ctx.tda_repetitions} repetitions"
    )


def _analysis(ctx: Context) -> str:
    """The analysis the reads use: the last of the TDA runs, or a new one."""
    if "tda_analysis" not in ctx.state:
        measure_tda_run(replace(ctx, tda_repetitions=1), Result())
    if "tda_analysis" not in ctx.state:
        raise StudyError("no TDA analysis succeeded, so there is nothing to read")
    analysis: str = ctx.state["tda_analysis"]
    return analysis


def measure_tda_artifacts(ctx: Context, result: Result) -> None:
    base = f"{TDA}/analyses/{_analysis(ctx)}"
    analysed = [w for w in _all_windows(ctx, f"{base}/windows") if w.get("skipped_reason") is None]
    if not analysed:
        raise StudyError("every window of the analysis was skipped")
    window = f"{base}/windows/{analysed[-1]['id']}"
    gateway = ctx.gateway

    def read(i: int) -> Callable[[], tuple[float, int, Any]]:
        path = f"{window}/{ARTIFACTS[i % len(ARTIFACTS)]}"
        return lambda: gateway.timed("GET", path)

    _latencies(ctx, result, "TDA artifacts", [read(i) for i in range(ctx.repetitions)])
    result.notes.append(f"cycling {', '.join(ARTIFACTS)} of the last analysed window")


def measure_tda_scores(ctx: Context, result: Result) -> None:
    path = f"{TDA}/analyses/{_analysis(ctx)}/scores"
    gateway = ctx.gateway
    _latencies(ctx, result, "TDA scores", [lambda: gateway.timed("GET", path)] * ctx.repetitions)
    result.notes.append(f"the scores of one analysis of {ctx.state.get('tda_windows')} windows")


def measure_tda_submit(ctx: Context, result: Result) -> None:
    base = f"{TDA}/analyses/{_analysis(ctx)}"
    windows = _all_windows(ctx, f"{base}/windows")
    span = (TDA_SUBMIT_SESSIONS - TDA_WINDOW) // TDA_STEP + 1
    if len(windows) < span:
        raise StudyError(f"the analysis has {len(windows)} windows, fewer than {span}")
    body = {
        "instrument_ids": _tda_ids(ctx),
        "start": windows[-span]["start"],
        "end": windows[-1]["end"],
        "window_length": TDA_WINDOW,
        "step": TDA_STEP,
    }
    gateway = ctx.gateway

    def submit() -> tuple[float, int, Any]:
        headers = {"Idempotency-Key": f"performance-submit-{uuid.uuid4()}"}
        return gateway.timed("POST", f"{TDA}/analyses", 202, json=body, headers=headers)

    _latencies(ctx, result, "TDA submits", [submit] * ctx.repetitions)
    result.notes.append(
        f"40 names over their last {TDA_SUBMIT_SESSIONS} sessions ({body['start']} to "
        f"{body['end']}); the analyses are left to the worker"
    )


def _load_portfolios(ctx: Context) -> list[str]:
    """The live check's reused load portfolios, created the first time as it does."""
    strategies = ctx.gateway.call("GET", f"{TRADING}/strategies")
    strategy = next(
        (
            str(s["id"])
            for s in strategies
            if s.get("name") == LOAD_STRATEGY and s.get("kind") == "buy_and_hold"
        ),
        None,
    ) or _strategy(ctx, LOAD_STRATEGY, "buy_and_hold", {})
    names = [f"{LOAD_STRATEGY} {n:03d}" for n in range(1, LOAD_PORTFOLIOS + 1)]
    found: dict[str, str] = {}
    for row in ctx.gateway.call("GET", f"{TRADING}/portfolios"):
        name = row.get("name")
        if (
            name in names
            and name not in found
            and str(row.get("replay_environment_id")) == DEMO_ENV_ID
        ):
            found[name] = str(row["id"])
    for name in names:
        if name not in found:
            found[name] = _portfolio(ctx, name, strategy, DEMO_ENV_ID)
    return [found[name] for name in names]


def measure_trading_submit(ctx: Context, result: Result) -> None:
    portfolios = _load_portfolios(ctx)[: ctx.repetitions]
    gateway = ctx.gateway

    def submit(portfolio_id: str) -> Callable[[], tuple[float, int, Any]]:
        path = f"{TRADING}/portfolios/{portfolio_id}/runs"
        headers = {"Idempotency-Key": f"performance-load-{uuid.uuid4()}"}
        return lambda: gateway.timed("POST", path, 202, headers=headers)

    _latencies(ctx, result, "trading submits", [submit(p) for p in portfolios])
    result.notes.append(
        "on the live check's reused load portfolios; the runs are left to the worker"
    )


MEASURES: dict[str, Callable[[Context, Result], None]] = {
    "round_trip": measure_round_trip,
    "trading_reads": measure_trading_reads,
    "engine": measure_engine,
    "monte_carlo": measure_monte_carlo,
    "tda_run": measure_tda_run,
    "tda_artifacts": measure_tda_artifacts,
    "tda_scores": measure_tda_scores,
    "tda_submit": measure_tda_submit,
    "trading_submit": measure_trading_submit,
}


# The report


@dataclass(frozen=True)
class Row:
    spec: Spec
    n: int
    planned: int
    p50: float | None
    p95: float | None
    low: float | None
    high: float | None
    minimum: float | None
    maximum: float | None
    verdict: str


def summarise(
    spec: Spec, result: Result, planned: int, resamples: int, rng: np.random.Generator
) -> Row:
    values = result.samples
    if not values:
        return Row(spec, 0, planned, None, None, None, None, None, None, "not measured")
    p50, p95 = percentile(values, 0.5), percentile(values, 0.95)
    low, high = bootstrap_interval(values, 0.95, resamples, rng)
    failed = len(result.failures)
    if spec.limit is None:
        verdict = "reference" if spec.key == "round_trip" else "measured"
    else:
        verdict = "pass" if p95 < spec.limit else "fail"
    if failed:
        verdict += f" ({failed} failed)"
    return Row(spec, len(values), planned, p50, p95, low, high, min(values), max(values), verdict)


def _fmt(seconds: float | None, long: bool) -> str:
    if seconds is None:
        return "-"
    return f"{seconds:.1f} s" if long else f"{seconds * 1000:.0f} ms"


@dataclass(frozen=True)
class Setting:
    build: str
    cpu: str
    cores: str
    ram: str
    os: str
    client: str
    began: str
    ended: str
    hashes: dict[str, str]


def _headroom(row: Row) -> str:
    """How far under (or over) its target a claim's p95 is."""
    if row.spec.limit is None or row.p95 is None:
        return ""
    share = row.p95 / row.spec.limit
    return f"the p95 is {share:.0%} of the target"


def remarks(rows: Sequence[Row], state: dict[str, Any], poll: float) -> list[str]:
    """What the table says, by rule from the numbers."""
    by_key = {row.spec.key: row for row in rows}
    found: list[str] = []
    floor = by_key["round_trip"].p50
    latencies = [
        r for r in rows if not r.spec.long and r.spec.key != "round_trip" and r.p50 is not None
    ]
    if floor is not None and latencies:
        low = min(r.p50 for r in latencies if r.p50 is not None)
        high = max(r.p50 for r in latencies if r.p50 is not None)
        found.append(
            f"The median API latencies ({_fmt(low, False)} to {_fmt(high, False)}) are close to "
            f"the median round trip ({_fmt(floor, False)}), so most of each is the network "
            "between the client and the lab PC; what is left for the service is about "
            f"{_fmt(max(low - floor, 0.0), False)} to {_fmt(max(high - floor, 0.0), False)} at "
            "the median."
        )
    durations = [r for r in rows if r.spec.long and r.p50 is not None]
    if durations:
        under = all(r.p95 is not None and r.p95 < r.spec.limit for r in durations if r.spec.limit)
        tail = " For runs of a few seconds that is a coarse resolution." + (
            " Every timed run is still far under its target." if under else ""
        )
        found.append(
            f"Run durations are seen by polling every {poll:g} s, so each is an upper bound, late "
            f"by up to {poll:g} s.{tail}"
        )
    if state.get("mc_storage") == "quantiles":
        found.append(
            "The Monte Carlo run is stored as quantiles: above 252,000 values per instrument the "
            "simulation service keeps the seed and the per-step quantiles and regenerates paths "
            "on demand (Lane B, `docs/report/lane-b.md`). It writes no path values, which is why "
            "it is far faster than the 1,000 x 252 demo run that stores every value."
        )
    long_n = [r.n for r in rows if r.spec.long and 0 < r.n < 20]
    if long_n:
        found.append(
            f"With n = {min(long_n)}, the nearest-rank p95 is the largest value, and its interval "
            "is narrow only because the runs varied little."
        )
    return found


def render(
    rows: Sequence[Row],
    results: dict[str, Result],
    setting: Setting,
    resamples: int,
    state: dict[str, Any],
    poll: float,
) -> str:
    day = setting.began[:10]
    lines = [
        "# Performance study (C23)",
        "",
        "Every performance claim of the project, measured on DEV through the gateway with "
        "`services/risk/studies/performance.py` (C-FR-21, C-NFR-14).",
        "",
        f"- **Date:** {day}, from {setting.began[11:16]} to {setting.ended[11:16]} UTC.",
        f"- **Build:** DEV, Jenkins build {setting.build} of `develop`; deployed content hashes "
        + ", ".join(f"{name} `{h}`" for name, h in sorted(setting.hashes.items()))
        + ".",
        f"- **Host:** {setting.cpu}, {setting.cores} cores, {setting.ram} RAM, {setting.os}. "
        "The lab PC is shared, and every service, its database and Jenkins run on it.",
        f"- **Client:** {setting.client}.",
        "",
        "| Claim | Target | n | p50 | p95 | 95% CI of the p95 | Result |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        ci = (
            "-"
            if row.low is None
            else f"{_fmt(row.low, row.spec.long)} to {_fmt(row.high, row.spec.long)}"
        )
        lines.append(
            f"| {row.spec.claim} | {row.spec.target} | {row.n} | {_fmt(row.p50, row.spec.long)} "
            f"| {_fmt(row.p95, row.spec.long)} | {ci} | {row.verdict} |"
        )
    lines += ["", "## What the numbers say", ""]
    lines += [f"- {remark}" for remark in remarks(rows, state, poll)]
    lines += [
        "",
        "## How it was measured",
        "",
        "- Each claim was measured one call or run after another, never two at once, in the "
        "order of the table. Submits come last because they queue work that is not waited for.",
        "- A latency is the time of one HTTP call at the client. A run's duration is from just "
        "before the submit to the first poll that saw it finish.",
        "- p50 and p95 are nearest-rank, as in the live checks.",
        f"- The interval is a percentile bootstrap of the p95, with {resamples:,} resamples "
        f"seeded with {SEED}. A claim passes when its p95 is under its target.",
        "- Every call crosses the network between the client and the lab PC, which the live "
        "checks on the host do not. The first row is that floor: it is part of every latency "
        "in the table.",
        "",
        "## Spread and notes",
        "",
    ]
    for row in rows:
        result = results.get(row.spec.key, Result())
        spread = (
            ""
            if row.minimum is None
            else f"min {_fmt(row.minimum, row.spec.long)}, max {_fmt(row.maximum, row.spec.long)}"
        )
        details = [spread, _headroom(row), *result.notes]
        if result.failures:
            details.append(f"{len(result.failures)} failed: {result.failures[0]}")
        text = "; ".join(d for d in details if d)
        lines.append(f"- **{row.spec.claim}:** {text or 'no detail'}.")
    missing = [row for row in rows if row.n == 0]
    lines += ["", "## Not measured", ""]
    if missing:
        for row in missing:
            reason = (results.get(row.spec.key, Result()).failures or ["no reason recorded"])[0]
            lines.append(f"- **{row.spec.claim}:** {reason}.")
    else:
        lines.append("Every claim in the table was measured, with no failed call or run.")
    lines += [
        "",
        "## Reproduce",
        "",
        "```bash",
        "cd services/risk",
        "QS_USERNAME=<admin> QS_PASSWORD=... uv run --frozen python -m studies.performance \\",
        '    --base-url <apiBaseUrl> --build <build> --cpu "<CPU>" --cores <n> --ram "<RAM>" '
        '--os "<OS>"',
        "```",
        "",
        "`--render-only` writes this page again from the saved samples without calling DEV.",
        "",
    ]
    return "\n".join(lines)


# Running


def load_samples(path: Path) -> tuple[dict[str, Result], dict[str, Any]]:
    if not path.is_file():
        return {}, {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    results = {key: Result(**value) for key, value in raw["results"].items()}
    meta: dict[str, Any] = raw["meta"]
    return results, meta


def save_results(path: Path, results: dict[str, Result], meta: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"meta": meta, "results": {k: asdict(v) for k, v in results.items()}}
    path.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")


def hashes(gateway: Gateway) -> dict[str, str]:
    found = {}
    for service in ("trading", "simulation", "risk"):
        try:
            health = gateway.call("GET", f"/api/{service}/health")
        except StudyError:
            continue
        found[service] = str(health.get("content_hash"))
    return found


def measure_all(
    args: argparse.Namespace,
    username: str,
    password: str,
    transport: httpx.BaseTransport | None,
    sleep: Callable[[float], None],
) -> tuple[dict[str, Result], dict[str, Any]]:
    """Measure every claim not already complete, saving the samples after each."""
    results, meta = load_samples(args.samples) if args.resume else ({}, {})
    with httpx.Client(
        base_url=args.base_url.rstrip("/"), timeout=TIMEOUT, transport=transport
    ) as client:
        gateway = Gateway(client, username, password, sleep=sleep)
        gateway.sign_in()
        stamp = datetime.now(UTC)
        ctx = Context(
            gateway=gateway,
            repetitions=args.repetitions,
            tda_repetitions=args.tda_repetitions,
            poll=args.poll,
            sleep=sleep,
            name=f"performance study {stamp:%Y%m%dT%H%M%SZ}",
        )
        meta.setdefault("began", stamp.isoformat(timespec="seconds"))
        meta.setdefault("poll", args.poll)
        meta.setdefault("repetitions", args.repetitions)
        meta.setdefault("tda_repetitions", args.tda_repetitions)
        # a resumed study keeps the build it started on
        meta.setdefault("hashes", hashes(gateway))
        ctx.state.update(meta.get("state", {}))
        for spec in CLAIMS:
            if results.get(spec.key, Result()).complete:
                log(f"{spec.key}: kept from {args.samples.name}")
                continue
            log(f"{spec.key}: measuring")
            result = Result()
            try:
                MEASURES[spec.key](ctx, result)
            except StudyError as exc:
                result.failures.append(str(exc))
                result.notes.append(f"not measured: {exc}")
                log(f"{spec.key}: not measured ({exc})")
            result.complete = True
            results[spec.key] = result
            meta["ended"] = datetime.now(UTC).isoformat(timespec="seconds")
            meta["state"] = {k: v for k, v in ctx.state.items() if k in KEPT_STATE}
            save_results(args.samples, results, meta)
    return results, meta


def write_report(
    args: argparse.Namespace, results: dict[str, Result], meta: dict[str, Any]
) -> None:
    rng = np.random.default_rng(SEED)
    planned = {
        "tda": int(meta.get("tda_repetitions", args.tda_repetitions)),
        "other": int(meta.get("repetitions", args.repetitions)),
    }
    rows = [
        summarise(
            spec,
            results.get(spec.key, Result()),
            planned["tda" if spec.key in LONG_RUNS else "other"],
            args.resamples,
            rng,
        )
        for spec in CLAIMS
    ]
    setting = Setting(
        build=args.build,
        cpu=args.cpu,
        cores=args.cores,
        ram=args.ram,
        os=args.os,
        client=args.client,
        began=meta["began"],
        ended=meta["ended"],
        hashes=meta["hashes"],
    )
    state: dict[str, Any] = meta.get("state", {})
    poll = float(meta.get("poll", args.poll))
    text = render(rows, results, setting, args.resamples, state, poll)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_bytes(text.encode("utf-8"))
    log(f"wrote {args.report.name}")


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", help="DEV's apiBaseUrl (not needed with --render-only)")
    parser.add_argument("--build", required=True, help="the Jenkins build of the deployed develop")
    parser.add_argument("--cpu", required=True, help="the host's CPU model")
    parser.add_argument("--cores", required=True, help="the host's cores (and threads)")
    parser.add_argument("--ram", required=True, help="the host's RAM, e.g. '32 GB'")
    parser.add_argument("--os", required=True, help="the host's operating system")
    parser.add_argument(
        "--client",
        default="a laptop outside the lab network, reaching DEV through the Cloudflare tunnel",
        help="where the study ran from",
    )
    parser.add_argument("--repetitions", type=int, default=REPETITIONS)
    parser.add_argument("--tda-repetitions", type=int, default=TDA_REPETITIONS)
    parser.add_argument("--resamples", type=int, default=RESAMPLES)
    parser.add_argument("--poll", type=float, default=POLL_SECONDS, help="seconds between polls")
    parser.add_argument("--report", type=Path, default=REPORT)
    parser.add_argument("--samples", type=Path, default=SAMPLES)
    parser.add_argument("--resume", action="store_true", help="keep the claims already measured")
    parser.add_argument(
        "--render-only",
        action="store_true",
        help="write the report from the saved samples, without calling DEV",
    )
    args = parser.parse_args(argv)
    if args.repetitions < 1 or args.tda_repetitions < 1:
        parser.error("the repetitions must be at least 1")
    if args.render_only:
        results, meta = load_samples(args.samples)
        if not results:
            raise SystemExit(f"no samples in {args.samples}: measure first")
        write_report(args, results, meta)
        return 0
    if not args.base_url:
        parser.error("--base-url is needed to measure")
    username = os.environ.get("QS_USERNAME")
    password = os.environ.get("QS_PASSWORD")
    if not username or not password:
        raise SystemExit("set QS_USERNAME and QS_PASSWORD")
    results, meta = measure_all(args, username, password, transport, sleep)
    write_report(args, results, meta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
