"""Live check of the Trading API and engine against a deployed environment.

Run by ci/scripts/trading-live-check.sh (inside the pinned uv image); standard library
only. Through the gateway it:

 1. waits for /api/trading/ready, and checks that an unauthenticated POST /strategies is
    refused (401);
 2. signs in as the admin test account and creates a uniquely named buy_and_hold strategy
    and a portfolio bound to the demo replay environment;
 3. submits a run with an Idempotency-Key, twice: both answers name the same job;
 4. signs in as the viewer test account: it may read the run but not start one (403);
 5. polls the run until it has succeeded (or fails on ``failed`` or the timeout);
 6. pages the whole event log and checks the chain: ``seq`` runs 1, 2, 3 without gaps,
    every ``prev_hash`` is the previous event's ``hash`` (the first has none), the log
    starts with RUN_STARTED and ends with RUN_COMPLETED, and the last hash and seq are the
    run result's ``final_hash`` and ``final_seq``;
 7. checks the projections against the log, and GET /ops/metrics (A-NFR-14): the admin
    sees queue depth, job durations and outbox backlog, the viewer is refused (403);
 8. J2 (QS_LIVE_J2_HTTP_ENV_ID and QS_LIVE_J2_FILE_ENV_ID): the same momentum strategy on
    a replay read over HTTP and on the same data from a demo file agrees on the
    fingerprint, the final value and every event apart from the environment it names;
    or, on the real feed (QS_LIVE_REAL_FEED), a momentum portfolio on an active replay of
    the market service runs twice to the same hash, and one on a path of a completed
    simulation run of the simulation service, and an ensemble of that run's first 20
    paths, computed twice to the same distribution hash (A20; each skipped while there
    is none); then A-NFR-01: runs the 40 x 252 benchmark in under 60 s (QS_LIVE_BENCHMARK_ENV_ID);
 9. last, the load step (QS_LIVE_LOAD): logs the queue depth, then finds (or, the first
    time, creates) the strategy "live check load" and the 100 portfolios "live check load
    001" to "100" on the demo environment, and submits one run for each, 10 at a time
    (QS_LIVE_LOAD_CONCURRENCY), each with a new Idempotency-Key; under that concurrent
    load the 202 must come back in under 800 ms at p95 (A-NFR-02). A 409 (a run from an
    earlier deploy still in progress) is left out of the timing; more than 10 of them fail
    the step. Then 100 reads spread over
    /fills, /value-series, /state, /metrics and /events of the portfolio of step 2, while
    those runs execute, in under 2 s at p95 (A-NFR-03). The 100 runs are not waited for.

Settings, from the environment (the passwords are never printed):
  QS_LIVE_BASE_URL          the gateway, e.g. http://host.docker.internal:8081
  QS_LIVE_ENV_ID            id of the demo replay environment the portfolio is bound to
  QS_LIVE_USERNAME          an account that may create strategies and portfolios
  QS_LIVE_PASSWORD
  QS_LIVE_VIEWER_USERNAME   optional: a viewer account for step 4 (same password)
  QS_LIVE_TIMEOUT_SECONDS   how long the run may take (default 180)
  QS_LIVE_J2_HTTP_ENV_ID    optional, with the next: a replay the worker reads over HTTP
  QS_LIVE_J2_FILE_ENV_ID    the demo environment holding the same data as a file
  QS_LIVE_REAL_FEED         optional: non-empty runs the real-feed check of step 8
  QS_LIVE_REAL_ENV_ID       optional: the market replay it uses (default: discovered)
  QS_LIVE_SIMULATION_RUN_ID optional: the simulation run it uses (default: discovered)
  QS_LIVE_SIMULATION_PATH   optional: the path of that run (default: its median path)
  QS_LIVE_BENCHMARK_ENV_ID  optional: the benchmark environment of step 8
  QS_LIVE_LOAD              optional: non-empty runs the load step (step 9)
  QS_LIVE_LOAD_CONCURRENCY  optional: submits in flight at once in step 9 (default 10)

``python trading_live_check.py --self-test`` runs the chain check's and the percentile's
own examples.
Exit code 0 when every check passed, 1 otherwise, with the reason on stderr.
"""

import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

TRADING = "/api/trading"
LOGIN = "/api/platform/auth/login"
PAGE_SIZE = 200
MAX_PAGES = 1000
POLL_SECONDS = 2.0
PROGRESS_EVERY_SECONDS = 15.0


class LiveCheckFailed(Exception):
    """A check did not hold; the message says which."""


def check_chain(events: Sequence[Mapping[str, Any]], final_hash: str, final_seq: int) -> None:
    """Checks a run's whole event log, in ``seq`` order, against its result.

    >>> log = [
    ...     {"seq": 1, "type": "RUN_STARTED", "prev_hash": None, "hash": "a"},
    ...     {"seq": 2, "type": "VALUED", "prev_hash": "a", "hash": "b"},
    ...     {"seq": 3, "type": "RUN_COMPLETED", "prev_hash": "b", "hash": "c"},
    ... ]
    >>> check_chain(log, "c", 3)
    >>> check_chain(log, "b", 3)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: the last event's hash c is not the run's final hash b
    >>> check_chain([log[0], log[2]], "c", 3)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: event 2 has seq 3: the log has a gap or is out of order
    >>> check_chain([log[0], {**log[1], "prev_hash": "x"}, log[2]], "c", 3)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: event 2: prev_hash x is not the hash of event 1 (a)
    >>> check_chain([{**log[0], "prev_hash": "z"}, *log[1:]], "c", 3)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: event 1 must have no prev_hash, has z
    >>> check_chain(log[:2], "b", 2)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: the log ends with VALUED, not RUN_COMPLETED
    >>> check_chain([], "c", 3)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: the run has no events
    """
    if not events:
        raise LiveCheckFailed("the run has no events")
    previous: Mapping[str, Any] | None = None
    for position, event in enumerate(events, start=1):
        if event.get("seq") != position:
            raise LiveCheckFailed(
                f"event {position} has seq {event.get('seq')}: the log has a gap or is out of order"
            )
        if previous is None:
            if event.get("prev_hash") is not None:
                raise LiveCheckFailed(f"event 1 must have no prev_hash, has {event['prev_hash']}")
        elif event.get("prev_hash") != previous.get("hash"):
            raise LiveCheckFailed(
                f"event {position}: prev_hash {event.get('prev_hash')} is not the hash of "
                f"event {position - 1} ({previous.get('hash')})"
            )
        previous = event
    first, last = events[0].get("type"), events[-1].get("type")
    if first != "RUN_STARTED":
        raise LiveCheckFailed(f"the log starts with {first}, not RUN_STARTED")
    if last != "RUN_COMPLETED":
        raise LiveCheckFailed(f"the log ends with {last}, not RUN_COMPLETED")
    if events[-1].get("hash") != final_hash:
        raise LiveCheckFailed(
            f"the last event's hash {events[-1].get('hash')} is not the run's final hash "
            f"{final_hash}"
        )
    if len(events) != final_seq:
        raise LiveCheckFailed(f"the log has {len(events)} events, the run reports {final_seq}")


def log(message: str) -> None:
    stamp = datetime.now(UTC).strftime("%H:%M:%S")
    print(f"[{stamp}] trading live check: {message}", flush=True)


class Api:
    """A tiny JSON client over the gateway."""

    def __init__(self, base_url: str) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise LiveCheckFailed(f"the base URL must be http(s), got {base_url}")
        self.base_url = base_url.rstrip("/")

    def call(
        self,
        method: str,
        path: str,
        *,
        token: str | None = None,
        body: object = None,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, object] | None = None,
    ) -> tuple[int, Any]:
        """Status and decoded JSON body (``None`` when empty or not JSON). Connection
        errors raise :class:`LiveCheckFailed`; HTTP errors are returned, not raised."""
        url = self.base_url + path
        if params:
            url += "?" + "&".join(f"{name}={value}" for name, value in params.items())
        data = None if body is None else json.dumps(body).encode()
        # http(s) only: the base URL is checked in __init__
        request = urllib.request.Request(url, data=data, method=method)  # noqa: S310
        request.add_header("Accept", "application/json")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        if token is not None:
            request.add_header("Authorization", f"Bearer {token}")
        for name, value in (headers or {}).items():
            request.add_header(name, value)
        try:
            with urllib.request.urlopen(request, timeout=20) as response:  # noqa: S310
                return response.status, _decode(response.read())
        except urllib.error.HTTPError as error:
            return error.code, _decode(error.read())
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            raise LiveCheckFailed(
                f"{method} {path}: cannot reach {self.base_url}: {error}"
            ) from None

    def expect(self, status: int, method: str, path: str, **kwargs: Any) -> Any:
        got, body = self.call(method, path, **kwargs)
        if got != status:
            raise LiveCheckFailed(
                f"{method} {path} answered {got}, expected {status}: {_short(body)}"
            )
        return body


def _decode(raw: bytes) -> Any:
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        return raw[:300].decode(errors="replace")


def _short(body: object) -> str:
    text = body if isinstance(body, str) else json.dumps(body)
    return text if len(text) <= 500 else text[:500] + "..."


def _setting(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if not value:
        raise LiveCheckFailed(f"{name} is not set")
    return value


def sign_in(api: Api, username: str, password: str) -> str:
    status, body = api.call("POST", LOGIN, body={"username": username, "password": password})
    if status != 200 or not isinstance(body, dict) or not body.get("access_token"):
        raise LiveCheckFailed(f"could not sign in as {username}: {status} {_short(body)}")
    return str(body["access_token"])


def wait_until_ready(api: Api, seconds: float = 60.0) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            status, body = api.call("GET", f"{TRADING}/ready")
        except LiveCheckFailed as error:
            status, body = 0, str(error)
        if status == 200:
            return
        if time.monotonic() > deadline:
            raise LiveCheckFailed(f"{TRADING}/ready is not ready: {status} {_short(body)}")
        time.sleep(POLL_SECONDS)


def wait_for_run(api: Api, token: str, run_path: str, timeout: float) -> dict[str, Any]:
    started = time.monotonic()
    last_report = -PROGRESS_EVERY_SECONDS
    last_state: tuple[object, object] | None = None
    while True:
        run = api.expect(200, "GET", run_path, token=token)
        state = (run.get("status"), run.get("progress"))
        elapsed = time.monotonic() - started
        if state != last_state or elapsed - last_report >= PROGRESS_EVERY_SECONDS:
            progress = float(run.get("progress") or 0)
            log(
                f"run {run['status']}, {progress:.0%} of sessions, attempt "
                f"{run.get('attempts')}/{run.get('max_attempts')}, {elapsed:.0f}s"
            )
            last_state, last_report = state, elapsed
        if run["status"] == "succeeded":
            return dict(run)
        if run["status"] == "failed":
            raise LiveCheckFailed(f"the run failed: {run.get('error')}")
        if elapsed > timeout:
            raise LiveCheckFailed(
                f"the run is still {run['status']} after {timeout:.0f}s "
                f"(progress {run.get('progress')}, error {run.get('error')})"
            )
        time.sleep(POLL_SECONDS)


def all_events(api: Api, token: str, events_path: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    after = 0
    for _ in range(MAX_PAGES):
        page = api.expect(
            200, "GET", events_path, token=token, params={"after_seq": after, "limit": PAGE_SIZE}
        )
        items = page.get("items") or []
        events += items
        cursor = page.get("next_cursor")
        if cursor is None:
            return events
        if not items or cursor != items[-1].get("seq") or len(items) != PAGE_SIZE:
            raise LiveCheckFailed(
                f"bad page after seq {after}: {len(items)} items, next_cursor {cursor}"
            )
        after = int(cursor)
    raise LiveCheckFailed(f"the log has more than {MAX_PAGES} pages")


def check_projections(
    api: Api,
    token: str,
    base: str,
    events: Sequence[Mapping[str, Any]],
    result: Mapping[str, Any],
) -> None:
    """The projection-backed routes agree with the log just checked: fills and value
    points match the ORDER_FILLED and VALUED events, state, verify, holdings and metrics
    end on the run's final seq and hash, and an admin rebuild reports identical."""
    final_hash, final_seq = result["final_hash"], result["final_seq"]
    filled = sum(1 for e in events if e.get("type") == "ORDER_FILLED")
    valued = sum(1 for e in events if e.get("type") == "VALUED")

    fills: list[Any] = []
    after = 0
    while True:
        page = api.expect(
            200, "GET", f"{base}/fills", token=token, params={"after_seq": after, "limit": 500}
        )
        fills.extend(page["items"])
        if page.get("next_cursor") is None:
            break
        after = page["next_cursor"]
    if len(fills) != filled:
        raise LiveCheckFailed(f"/fills lists {len(fills)} fills, the log has {filled}")

    series = api.expect(200, "GET", f"{base}/value-series", token=token)
    if len(series) != valued:
        raise LiveCheckFailed(f"/value-series has {len(series)} points, the log has {valued}")
    final_value = result.get("final_value")
    if final_value is not None and Decimal(series[-1]["value"]) != Decimal(str(final_value)):
        raise LiveCheckFailed(
            f"the last value point {series[-1]['value']} is not the run's {final_value}"
        )

    def ends_on_final(route: str, body: Mapping[str, Any], seq_key: str, hash_key: str) -> None:
        if body.get(seq_key) != final_seq or body.get(hash_key) != final_hash:
            raise LiveCheckFailed(
                f"{route} ends on seq {body.get(seq_key)} hash {body.get(hash_key)}, "
                f"not the run's seq {final_seq} hash {final_hash}"
            )

    ends_on_final("/state", api.expect(200, "GET", f"{base}/state", token=token), "seq", "hash")
    verify = api.expect(200, "GET", f"{base}/verify", token=token)
    if verify.get("valid") is not True:
        raise LiveCheckFailed(f"/verify reports a broken chain: {_short(verify)}")
    ends_on_final("/verify", verify, "last_seq", "last_hash")
    holdings = api.expect(200, "GET", f"{base}/holdings", token=token)
    if holdings.get("last_seq") != final_seq:
        raise LiveCheckFailed(f"/holdings is at seq {holdings.get('last_seq')}, not {final_seq}")
    metrics = api.expect(200, "GET", f"{base}/metrics", token=token)
    if metrics.get("trades") != filled:
        raise LiveCheckFailed(f"/metrics counts {metrics.get('trades')} trades, not {filled}")
    ends_on_final("/metrics", metrics, "final_seq", "final_hash")
    check_run_metrics(metrics, valued)
    rebuild = api.expect(200, "POST", f"{base}/rebuild", token=token)
    if rebuild.get("status") != "identical":
        raise LiveCheckFailed(f"rebuild found differences: {_short(rebuild)}")
    ends_on_final("rebuild", rebuild, "final_seq", "final_hash")
    log(
        f"projections agree with the log: {filled} fills, {valued} value points, "
        "state, verify, holdings, metrics and rebuild end on the final hash"
    )


def check_run_metrics(metrics: Mapping[str, Any], valued: int) -> None:
    """A-FR-14: the run's ratios come from the shared metrics library (K6), not pending.
    Total return is the final value over the initial capital; volatility and Sharpe need
    at least two returns, so they may be pending only for a run of fewer than 2 sessions
    (and Sharpe for a run whose value never moved)."""
    for name in ("total_return", "max_drawdown", "turnover"):
        if metrics.get(name) is None:
            raise LiveCheckFailed(f"/metrics {name} is still pending: {_short(metrics)}")
    if valued >= 2 and metrics.get("volatility") is None:
        raise LiveCheckFailed(f"/metrics volatility is pending after {valued} sessions")
    expected = Decimal(metrics["final_value"]) / Decimal(metrics["initial_capital"]) - 1
    if abs(Decimal(metrics["total_return"]) - expected) > Decimal("1e-9"):
        raise LiveCheckFailed(
            f"/metrics total_return {metrics['total_return']} is not final / initial - 1"
            f" = {expected:.12f}"
        )
    drawdown = Decimal(metrics["max_drawdown"])
    if not Decimal(0) <= drawdown <= Decimal(1):
        raise LiveCheckFailed(f"/metrics max_drawdown {drawdown} is outside [0, 1]")
    log(
        f"A-FR-14 run metrics from K6: total return {metrics['total_return']}, volatility "
        f"{metrics.get('volatility')}, Sharpe {metrics.get('sharpe')}, max drawdown "
        f"{metrics['max_drawdown']}, turnover {metrics['turnover']}"
    )


def check_one_active_run(api: Api, token: str, base: str, run_path: str, job_id: str) -> None:
    """A run with a new idempotency key while ``job_id`` is still queued or running is
    refused with 409 naming that job. If the first run already finished (a very fast
    worker), the rule cannot be observed and a second run is legitimately accepted."""
    other = {"Idempotency-Key": f"live-check-{uuid.uuid4()}"}
    status, body = api.call("POST", f"{base}/runs", token=token, headers=other)
    if status == 409:
        if not isinstance(body, dict) or body.get("job_id") != job_id:
            raise LiveCheckFailed(f"the 409 does not name the active job {job_id}: {_short(body)}")
        log("a second run while the first is active is refused (409 run-in-progress)")
        return
    if status == 202:
        current = api.expect(200, "GET", run_path, token=token)
        if current.get("status") in ("succeeded", "failed"):
            log("the first run had already finished, so the one-active-run rule was not observed")
            return
        raise LiveCheckFailed(
            f"a second run was accepted while job {job_id} is {current.get('status')}"
        )
    raise LiveCheckFailed(f"a second run key answered {status}: {_short(body)}")


BENCHMARK_LIMIT_SECONDS = 60.0


def run_benchmark(api: Api, token: str, env_id: str, name: str) -> None:
    """A-NFR-01: a momentum run over the 40-instrument, 252-session benchmark environment
    must succeed with an intact log in under 60 s, from submit to success."""
    strategy = api.expect(
        201,
        "POST",
        f"{TRADING}/strategies",
        token=token,
        body={
            "name": f"{name} benchmark",
            "kind": "momentum",
            "params": {
                "lookback": 60,
                "top_n": 10,
                "rebalance_every": 5,
                "max_position": "0.15",
            },
        },
    )
    portfolio = api.expect(
        201,
        "POST",
        f"{TRADING}/portfolios",
        token=token,
        body={
            "name": f"{name} benchmark",
            "strategy_id": strategy["id"],
            "initial_capital": "1000000",
            "cost_model": {"fixed": "1.00", "per_share": "0.005", "pct": "0.0005"},
            "slippage_model": {"kind": "volume", "bps": "10"},
            "replay_environment_id": env_id,
        },
    )
    base = f"{TRADING}/portfolios/{portfolio['id']}"
    started = time.monotonic()
    submitted = api.expect(
        202,
        "POST",
        f"{base}/runs",
        token=token,
        headers={"Idempotency-Key": f"live-benchmark-{uuid.uuid4()}"},
    )
    run = wait_for_run(
        api, token, f"{base}/runs/{submitted['job_id']}", 2 * BENCHMARK_LIMIT_SECONDS
    )
    elapsed = time.monotonic() - started
    result = run.get("result") or {}
    events = all_events(api, token, f"{base}/events")
    check_chain(events, result.get("final_hash", ""), result.get("final_seq", -1))
    sessions = sum(1 for e in events if e.get("type") == "TICK")
    if elapsed >= BENCHMARK_LIMIT_SECONDS:
        raise LiveCheckFailed(
            f"A-NFR-01: the benchmark run took {elapsed:.1f}s, over {BENCHMARK_LIMIT_SECONDS:.0f}s"
        )
    log(
        f"A-NFR-01 benchmark: {sessions} sessions, {len(events)} events, chain intact, "
        f"{elapsed:.1f}s from submit to success (limit {BENCHMARK_LIMIT_SECONDS:.0f}s)"
    )


# An order id is derived from the portfolio id and the seq (engine/core.py order_id_for), so
# it differs between two portfolios; the events are compared position by position anyway
ENVIRONMENT_KEYS = frozenset({"spec", "environment", "env_id", "portfolio_id", "order_id"})


def without_environment(value: Any) -> Any:
    """An event payload without what names its environment or portfolio, so two runs of the
    same strategy on the same data can be compared although they are bound apart.

    >>> without_environment({"env_id": "a", "bars": [{"env_id": "a", "close": "1"}]})
    {'bars': [{'close': '1'}]}
    >>> without_environment({"order_id": "p1-43", "side": "buy"})
    {'side': 'buy'}
    """
    if isinstance(value, Mapping):
        return {k: without_environment(v) for k, v in value.items() if k not in ENVIRONMENT_KEYS}
    if isinstance(value, list):
        return [without_environment(v) for v in value]
    return value


def check_j2(api: Api, token: str, http_env_id: str, file_env_id: str, name: str) -> None:
    """J2 on the deployed worker: one strategy, two portfolios with the same assumptions,
    one bound to a replay the worker reads over HTTP (the feed), one to the same data as a
    demo file. Both must succeed with intact chains and agree on the source fingerprint,
    the final value and every event apart from the environment it names; their final hashes
    differ only because each spec names its own environment."""
    strategy = api.expect(
        201,
        "POST",
        f"{TRADING}/strategies",
        token=token,
        body={
            "name": f"{name} j2",
            "kind": "momentum",
            "params": {"lookback": 20, "top_n": 2, "rebalance_every": 5, "max_position": "0.5"},
        },
    )
    runs: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
    for label, env_id in (("http", http_env_id), ("file", file_env_id)):
        portfolio = api.expect(
            201,
            "POST",
            f"{TRADING}/portfolios",
            token=token,
            body={
                "name": f"{name} j2 {label}",
                "strategy_id": strategy["id"],
                "initial_capital": "100000",
                "cost_model": {"fixed": "1.00", "per_share": "0", "pct": "0.0005"},
                "slippage_model": {"kind": "fixed_bps", "bps": "10"},
                "replay_environment_id": env_id,
            },
        )
        base = f"{TRADING}/portfolios/{portfolio['id']}"
        submitted = api.expect(
            202,
            "POST",
            f"{base}/runs",
            token=token,
            headers={"Idempotency-Key": f"live-j2-{uuid.uuid4()}"},
        )
        run = wait_for_run(api, token, f"{base}/runs/{submitted['job_id']}", 180.0)
        result = run.get("result") or {}
        events = all_events(api, token, f"{base}/events")
        check_chain(events, result.get("final_hash", ""), result.get("final_seq", -1))
        runs[label] = (result, events)
    (over_http, http_events), (over_file, file_events) = runs["http"], runs["file"]
    for field in ("source_fingerprint", "sessions", "final_seq", "final_value"):
        if over_http.get(field) != over_file.get(field):
            raise LiveCheckFailed(
                f"J2: the {field} over HTTP ({over_http.get(field)}) is not the one from the "
                f"file ({over_file.get(field)})"
            )
    for position, (a, b) in enumerate(zip(http_events, file_events, strict=True), start=1):
        if a.get("type") != b.get("type") or without_environment(
            a.get("payload")
        ) != without_environment(b.get("payload")):
            raise LiveCheckFailed(
                f"J2: event {position} differs: {a.get('type')} over HTTP, "
                f"{b.get('type')} from the file"
            )
    log(
        f"J2 on the deployed worker: {over_http.get('sessions')} sessions, "
        f"{len(http_events)} events read over HTTP equal the file run apart from the "
        f"environment; fingerprint {over_http.get('source_fingerprint')}, final value "
        f"{over_http.get('final_value')}"
    )


MARKET = "/api/market"


def real_replay(api: Api, token: str) -> tuple[str, str] | str:
    """An active historical replay of the market service whose ticks answer, as (id, name),
    or why there is none. QS_LIVE_REAL_ENV_ID picks one."""
    chosen = os.environ.get("QS_LIVE_REAL_ENV_ID", "").strip()
    if chosen:
        return chosen, chosen
    listed = api.expect(
        200, "GET", f"{MARKET}/environments", token=token, params={"type": "historical_replay"}
    )
    active = [e for e in listed or [] if isinstance(e, dict) and e.get("status") == "active"]
    if not active:
        return "the market service has no active historical replay environment"
    statuses = []
    for environment in active:
        status, _ = api.call(
            "GET",
            f"{MARKET}/environments/{environment['id']}/ticks",
            token=token,
            params={"limit": 1},
        )
        if status == 200:
            return str(environment["id"]), str(environment.get("name", environment["id"]))
        statuses.append(f"{environment.get('name')}: {status}")
    return f"no active replay serves its ticks ({', '.join(statuses)})"


def run_twice(
    api: Api, token: str, name: str, label: str, binding: Mapping[str, Any]
) -> tuple[dict[str, Any], int]:
    """A momentum portfolio bound by ``binding`` (a replay, or a simulation run and path) is
    run twice on the deployed worker, which reads the feed over HTTP with its service token.
    Each run must succeed with an intact chain, and the second must recompute the same log:
    the same fingerprint, sessions, final value and final hash. Returns the first result and
    its event count."""
    strategy = api.expect(
        201,
        "POST",
        f"{TRADING}/strategies",
        token=token,
        body={
            "name": f"{name} {label}",
            "kind": "momentum",
            "params": {"lookback": 20, "top_n": 2, "rebalance_every": 5, "max_position": "0.5"},
        },
    )
    portfolio = api.expect(
        201,
        "POST",
        f"{TRADING}/portfolios",
        token=token,
        body={
            "name": f"{name} {label}",
            "strategy_id": strategy["id"],
            "initial_capital": "100000",
            "cost_model": {"fixed": "1.00", "per_share": "0", "pct": "0.0005"},
            "slippage_model": {"kind": "fixed_bps", "bps": "10"},
            **binding,
        },
    )
    base = f"{TRADING}/portfolios/{portfolio['id']}"
    results = []
    for _ in range(2):
        submitted = api.expect(
            202,
            "POST",
            f"{base}/runs",
            token=token,
            headers={"Idempotency-Key": f"live-{label.replace(' ', '-')}-{uuid.uuid4()}"},
        )
        run = wait_for_run(api, token, f"{base}/runs/{submitted['job_id']}", 300.0)
        result = run.get("result") or {}
        events = all_events(api, token, f"{base}/events")
        check_chain(events, result.get("final_hash", ""), result.get("final_seq", -1))
        results.append((result, len(events)))
    (first, count), (second, _) = results
    for field in ("source_fingerprint", "sessions", "final_seq", "final_value", "final_hash"):
        if first.get(field) != second.get(field):
            raise LiveCheckFailed(
                f"{label}: the rerun's {field} ({second.get(field)}) is not the first "
                f"run's ({first.get(field)})"
            )
    return first, count


def check_real_feed(api: Api, token: str, name: str) -> None:
    """The real market feed: a momentum portfolio on an active replay of the market service,
    run twice to the same hash (:func:`run_twice`). Without such a replay the step is skipped
    with the reason, so the deploy does not wait on the market data."""
    found = real_replay(api, token)
    if isinstance(found, str):
        log(f"real market feed: skipped, {found}")
        return
    env_id, env_name = found
    first, count = run_twice(api, token, name, "real feed", {"replay_environment_id": env_id})
    log(
        f"real market feed: {env_name}: {first.get('sessions')} sessions, {count} events read "
        f"over HTTP from the market service, chain intact, rerun to the same hash; "
        f"fingerprint {first.get('source_fingerprint')}, final value {first.get('final_value')}"
    )


SIMULATION = "/api/simulation"


def simulation_path(api: Api, token: str) -> tuple[str, int, str] | str:
    """A completed simulation run whose path ticks answer, as (run id, path index, a label),
    or why there is none. QS_LIVE_SIMULATION_RUN_ID picks the run (its median path, or
    QS_LIVE_SIMULATION_PATH)."""
    chosen = os.environ.get("QS_LIVE_SIMULATION_RUN_ID", "").strip()
    if chosen:
        run = api.expect(200, "GET", f"{SIMULATION}/runs/{chosen}", token=token)
        path = os.environ.get("QS_LIVE_SIMULATION_PATH", "").strip()
        index = int(path) if path else int(run.get("median_path_index") or 0)
        return chosen, index, f"run {chosen}"
    listed = api.expect(
        200, "GET", f"{SIMULATION}/runs", token=token, params={"status": "completed", "limit": 20}
    )
    runs = [r for r in (listed or {}).get("items", []) if isinstance(r, dict)]
    if not runs:
        return "the simulation service has no completed run"
    statuses = []
    for run in runs:
        index = int(run.get("median_path_index") or 0)
        status, _ = api.call(
            "GET",
            f"{SIMULATION}/runs/{run['id']}/ticks",
            token=token,
            params={"path": index, "limit": 1},
        )
        if status == 200:
            symbols = ", ".join(run.get("symbols") or [])
            return str(run["id"]), index, f"{run.get('model')} run on {symbols}"
        statuses.append(f"{run['id']}: {status}")
    return f"no completed run serves its path ticks ({', '.join(statuses[:5])})"


def check_simulation_path(api: Api, token: str, name: str) -> None:
    """The simulation feed: a momentum portfolio on one path of a completed Monte Carlo run
    of the simulation service, run twice to the same hash (:func:`run_twice`). Without such
    a run the step is skipped with the reason."""
    found = simulation_path(api, token)
    if isinstance(found, str):
        log(f"simulation path: skipped, {found}")
        return
    run_id, index, label = found
    first, count = run_twice(
        api,
        token,
        name,
        "simulation path",
        {"simulation_run_id": run_id, "path_index": index},
    )
    log(
        f"simulation path: {label}, path {index}: {first.get('sessions')} sessions, {count} "
        f"events read over HTTP from the simulation service, chain intact, rerun to the same "
        f"hash; fingerprint {first.get('source_fingerprint')}, final value "
        f"{first.get('final_value')}"
    )


ENSEMBLE_PATHS = 20
"""Paths the live ensemble runs: enough for K6's VaR (20 returns), short enough for DEV."""


def check_ensemble(api: Api, token: str, name: str) -> None:
    """The ensemble backtest (A20, I2-48): a momentum portfolio on a completed simulation run
    is run over its first paths (at most 20) as an ensemble, twice (the second with a new
    Idempotency-Key, so it is computed again from scratch). Both must succeed over every path
    with the same distribution hash, P(loss) and VaR: the same seed gives the same
    distribution. Without such a run the step is skipped with the reason."""
    found = simulation_path(api, token)
    if isinstance(found, str):
        log(f"ensemble: skipped, {found}")
        return
    run_id, _, label = found
    run = api.expect(200, "GET", f"{SIMULATION}/runs/{run_id}", token=token)
    paths = min(ENSEMBLE_PATHS, int(run.get("n_paths") or 1))
    strategy = api.expect(
        201,
        "POST",
        f"{TRADING}/strategies",
        token=token,
        body={
            "name": f"{name} ensemble",
            "kind": "momentum",
            "params": {"lookback": 20, "top_n": 2, "rebalance_every": 5, "max_position": "0.5"},
        },
    )
    portfolio = api.expect(
        201,
        "POST",
        f"{TRADING}/portfolios",
        token=token,
        body={
            "name": f"{name} ensemble",
            "strategy_id": strategy["id"],
            "initial_capital": "100000",
            "cost_model": {"fixed": "1.00", "per_share": "0", "pct": "0.0005"},
            "slippage_model": {"kind": "fixed_bps", "bps": "10"},
            "simulation_run_id": run_id,
            "path_index": 0,
        },
    )
    base = f"{TRADING}/portfolios/{portfolio['id']}/ensembles"
    started = time.monotonic()
    results = []
    for key in (None, f"live-ensemble-{uuid.uuid4()}"):
        headers = {"Idempotency-Key": key} if key else None
        accepted = api.expect(
            202, "POST", base, token=token, body={"paths": paths}, headers=headers
        )
        done = wait_for_run(api, token, f"{base}/{accepted['ensemble_id']}", 600.0)
        if len(done.get("outcomes") or []) != paths:
            raise LiveCheckFailed(
                f"ensemble {accepted['ensemble_id']} stored {len(done.get('outcomes') or [])} "
                f"of {paths} paths"
            )
        results.append(done)
    first, second = results
    if first["id"] == second["id"]:
        raise LiveCheckFailed("a new Idempotency-Key returned the same ensemble")
    for field in ("distribution_hash", "p_loss", "mean_return", "var_95", "cvar_95"):
        if first.get(field) != second.get(field):
            raise LiveCheckFailed(
                f"ensemble: the second ensemble's {field} ({second.get(field)}) is not the "
                f"first's ({first.get(field)})"
            )
    log(
        f"ensemble: {label}, {paths} paths twice in {time.monotonic() - started:.0f}s, the same "
        f"distribution {first.get('distribution_hash')}; P(loss) {first.get('p_loss')}, mean "
        f"return {first.get('mean_return')}, VaR95 {first.get('var_95')}, CVaR95 "
        f"{first.get('cvar_95')}"
    )


def percentile(values: Sequence[float], share: float) -> float:
    """Nearest-rank percentile: the smallest value with at least ``share`` of the values at
    or below it.

    >>> latencies = [float(n) for n in range(1, 101)]
    >>> percentile(latencies, 0.95), percentile(latencies, 0.5), percentile(latencies, 1.0)
    (95.0, 50.0, 100.0)
    >>> percentile([0.3, 0.1, 0.2], 0.5)
    0.2
    >>> percentile([float(n) for n in range(1, 21)], 0.95)
    19.0
    >>> percentile([7.0], 0.95)
    7.0
    >>> percentile([], 0.95)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: no values to take a percentile of
    """
    if not values:
        raise LiveCheckFailed("no values to take a percentile of")
    ordered = sorted(values)
    # Rounded first, so that 20 x 0.95 is rank 19 and not 20 by a binary rounding error
    rank = max(1, math.ceil(round(len(ordered) * share, 9)))
    return ordered[min(rank, len(ordered)) - 1]


def latency_summary(seconds: Sequence[float]) -> str:
    """p50, p95 and max in milliseconds.

    >>> latency_summary([0.4, 0.1, 0.3, 0.2])
    'p50 200 ms, p95 400 ms, max 400 ms'
    """
    p50, p95 = percentile(seconds, 0.5), percentile(seconds, 0.95)
    return f"p50 {p50 * 1000:.0f} ms, p95 {p95 * 1000:.0f} ms, max {max(seconds) * 1000:.0f} ms"


def check_ops_metrics(api: Api, token: str, viewer_token: str | None) -> None:
    """A-NFR-14: GET /ops/metrics shows the engine.run queue depth by status, the recent
    job durations and the outbox backlog, to admins only."""
    ops = api.expect(200, "GET", f"{TRADING}/ops/metrics", token=token)
    queue, durations, outbox = ops.get("queue"), ops.get("durations"), ops.get("outbox")
    if not (isinstance(queue, dict) and isinstance(durations, dict) and isinstance(outbox, dict)):
        raise LiveCheckFailed(f"/ops/metrics lacks queue, durations or outbox: {_short(ops)}")
    required = (
        ("queue", queue, ("queued", "running", "succeeded", "failed")),
        ("durations", durations, ("count",)),
        ("outbox", outbox, ("pending",)),
    )
    for where, body, keys in required:
        for key in keys:
            if not isinstance(body.get(key), int):
                raise LiveCheckFailed(f"/ops/metrics {where}.{key} is not a count: {_short(ops)}")
    if queue["succeeded"] < 1 or durations["count"] < 1:
        raise LiveCheckFailed(f"/ops/metrics does not count the finished run: {_short(ops)}")
    refused = ""
    if viewer_token is not None:
        api.expect(403, "GET", f"{TRADING}/ops/metrics", token=viewer_token)
        refused = "; the viewer is refused (403)"
    log(
        f"A-NFR-14 /ops/metrics: queue {queue['queued']} queued, {queue['running']} running, "
        f"{queue['succeeded']} succeeded, {queue['failed']} failed; p95 duration "
        f"{durations.get('p95_seconds')}s over the last {durations['count']} runs; outbox "
        f"backlog {outbox['pending']} (oldest {outbox.get('oldest_pending_seconds')}s){refused}"
    )


LOAD_RUNS = 100
LOAD_READS = 100
SUBMIT_P95_LIMIT_SECONDS = 0.8
LOAD_CONCURRENCY = 10
"""Run submits in flight at once during the load step (A-NFR-02 is a load measurement)."""
READ_P95_LIMIT_SECONDS = 2.0
READ_ROUTES = ("/fills", "/value-series", "/state", "/metrics", "/events")


def timed_call(api: Api, status: int, method: str, path: str, **kwargs: Any) -> tuple[float, Any]:
    """Seconds the call took and its body; any status other than ``status`` fails."""
    started = time.perf_counter()
    got, body = api.call(method, path, **kwargs)
    elapsed = time.perf_counter() - started
    if got != status:
        raise LiveCheckFailed(f"{method} {path} answered {got}, expected {status}: {_short(body)}")
    return elapsed, body


LOAD_STRATEGY = "live check load"
MAX_IN_PROGRESS = 10
"""Load submits a run still in progress from an earlier deploy may refuse (409)."""


def load_portfolio_names(count: int = LOAD_RUNS) -> list[str]:
    """The fixed names of the load portfolios, reused by every deploy.

    >>> names = load_portfolio_names()
    >>> len(names), names[0], names[-1]
    (100, 'live check load 001', 'live check load 100')
    """
    return [f"{LOAD_STRATEGY} {n:03d}" for n in range(1, count + 1)]


def find_load_portfolios(
    portfolios: Sequence[Mapping[str, Any]], names: Sequence[str], env_id: str
) -> tuple[dict[str, str], list[str]]:
    """The ids of the load portfolios that exist already (by name, on ``env_id``; the
    first wins if a name repeats), and the names still missing, in order.

    >>> listed = [
    ...     {"id": "p2", "name": "live check load 002", "replay_environment_id": "env"},
    ...     {"id": "x", "name": "live check load 001", "replay_environment_id": "other"},
    ...     {"id": "p2b", "name": "live check load 002", "replay_environment_id": "env"},
    ...     {"id": "y", "name": "something else", "replay_environment_id": "env"},
    ... ]
    >>> find_load_portfolios(listed, load_portfolio_names(3), "env")
    ({'live check load 002': 'p2'}, ['live check load 001', 'live check load 003'])
    """
    wanted = set(names)
    found: dict[str, str] = {}
    for portfolio in portfolios:
        name = portfolio.get("name")
        if (
            isinstance(name, str)
            and name in wanted
            and name not in found
            and str(portfolio.get("replay_environment_id")) == env_id
        ):
            found[name] = str(portfolio["id"])
    return found, [name for name in names if name not in found]


def load_portfolios(api: Api, token: str, env_id: str) -> list[str]:
    """The ids of the 100 load portfolios, in name order. The first deploy creates the
    strategy and the portfolios; later deploys find them and create nothing."""
    strategies = api.expect(200, "GET", f"{TRADING}/strategies", token=token)
    strategy_id = next(
        (
            str(s["id"])
            for s in strategies
            if s.get("name") == LOAD_STRATEGY and s.get("kind") == "buy_and_hold"
        ),
        None,
    )
    if strategy_id is None:
        created = api.expect(
            201,
            "POST",
            f"{TRADING}/strategies",
            token=token,
            body={"name": LOAD_STRATEGY, "kind": "buy_and_hold", "params": {}},
        )
        strategy_id = str(created["id"])
        log(f"created the load strategy '{LOAD_STRATEGY}' ({strategy_id})")
    names = load_portfolio_names()
    listed = api.expect(200, "GET", f"{TRADING}/portfolios", token=token)
    found, missing = find_load_portfolios(listed, names, env_id)
    for name in missing:
        portfolio = api.expect(
            201,
            "POST",
            f"{TRADING}/portfolios",
            token=token,
            body={
                "name": name,
                "strategy_id": strategy_id,
                "initial_capital": "10000",
                "replay_environment_id": env_id,
            },
        )
        found[name] = str(portfolio["id"])
    log(f"load portfolios: {len(names) - len(missing)} reused, {len(missing)} created")
    return [found[name] for name in names]


def run_concurrently[T, R](work: Callable[[T], R], items: Sequence[T], concurrency: int) -> list[R]:
    """``work`` on every item, at most ``concurrency`` at a time; the results in the
    items' order. The first exception raised is re-raised once all calls have ended.

    >>> import threading
    >>> lock, active, peak = threading.Lock(), [0], [0]
    >>> def square(n: int) -> int:
    ...     with lock:
    ...         active[0] += 1
    ...         peak[0] = max(peak[0], active[0])
    ...     time.sleep(0.01)
    ...     with lock:
    ...         active[0] -= 1
    ...     return n * n
    >>> run_concurrently(square, list(range(12)), 4)
    [0, 1, 4, 9, 16, 25, 36, 49, 64, 81, 100, 121]
    >>> 1 < peak[0] <= 4
    True
    >>> run_concurrently(square, [], 4)
    []
    """
    if concurrency < 1:
        raise LiveCheckFailed(f"the concurrency must be at least 1, got {concurrency}")
    if not items:
        return []
    with ThreadPoolExecutor(max_workers=min(concurrency, len(items))) as pool:
        return list(pool.map(work, items))


def load_concurrency() -> int:
    raw = _setting("QS_LIVE_LOAD_CONCURRENCY", str(LOAD_CONCURRENCY))
    try:
        return int(raw)
    except ValueError:
        raise LiveCheckFailed(f"QS_LIVE_LOAD_CONCURRENCY must be a whole number: {raw}") from None


def run_load(api: Api, token: str, env_id: str, read_base: str) -> None:
    """A-NFR-02 and A-NFR-03 (step 9). Runs last: the runs it queues are left to the
    worker, so nothing after it waits behind them. It reuses the same strategy and 100
    portfolios on every deploy; a finished portfolio accepts a new run, which finds its
    log complete, so after the first deploy the runs clear almost at once."""
    before = api.expect(200, "GET", f"{TRADING}/ops/metrics", token=token).get("queue") or {}
    log(
        f"before the load step: {before.get('queued')} engine runs queued, "
        f"{before.get('running')} running (oldest queued {before.get('oldest_queued_seconds')}s)"
    )
    portfolios = load_portfolios(api, token, env_id)
    concurrency = load_concurrency()

    def submit(portfolio_id: str) -> tuple[str, int, Any, float]:
        path = f"{TRADING}/portfolios/{portfolio_id}/runs"
        key = {"Idempotency-Key": f"live-load-{uuid.uuid4()}"}
        started = time.perf_counter()
        status, accepted = api.call("POST", path, token=token, headers=key)
        return path, status, accepted, time.perf_counter() - started

    wall_started = time.perf_counter()
    answers = run_concurrently(submit, portfolios, concurrency)
    wall = time.perf_counter() - wall_started
    submits: list[float] = []
    in_progress = 0
    for n, (path, status, accepted, elapsed) in enumerate(answers, start=1):
        if status == 409:
            # A run of this portfolio from an earlier deploy is still queued or running
            in_progress += 1
            continue
        if status != 202:
            raise LiveCheckFailed(
                f"POST {path} answered {status}, expected 202: {_short(accepted)}"
            )
        if accepted.get("created") is not True:
            raise LiveCheckFailed(f"load run {n} is not a new job: {_short(accepted)}")
        submits.append(elapsed)
    if in_progress:
        log(f"{in_progress} load submits refused (409 run-in-progress), left out of the timing")
    if in_progress > MAX_IN_PROGRESS:
        raise LiveCheckFailed(
            f"A-NFR-02: {in_progress} of {LOAD_RUNS} load portfolios still have a run in "
            f"progress from an earlier deploy (at most {MAX_IN_PROGRESS}); the worker is "
            "not keeping up"
        )
    p95 = percentile(submits, 0.95)
    log(
        f"A-NFR-02 {len(submits)} run submits, {concurrency} at a time, in {wall:.1f}s "
        f"({len(answers) / wall:.0f}/s): {latency_summary(submits)}"
    )
    if p95 >= SUBMIT_P95_LIMIT_SECONDS:
        raise LiveCheckFailed(
            f"A-NFR-02: the run submit p95 is {p95 * 1000:.0f} ms, over "
            f"{SUBMIT_P95_LIMIT_SECONDS * 1000:.0f} ms ({latency_summary(submits)})"
        )

    reads: list[float] = []
    for n in range(LOAD_READS):
        route = READ_ROUTES[n % len(READ_ROUTES)]
        elapsed, _ = timed_call(api, 200, "GET", f"{read_base}{route}", token=token)
        reads.append(elapsed)
    p95 = percentile(reads, 0.95)
    log(f"A-NFR-03 {LOAD_READS} projection and metrics reads: {latency_summary(reads)}")
    if p95 >= READ_P95_LIMIT_SECONDS:
        raise LiveCheckFailed(
            f"A-NFR-03: the projection and metrics read p95 is {p95 * 1000:.0f} ms, over "
            f"{READ_P95_LIMIT_SECONDS * 1000:.0f} ms ({latency_summary(reads)})"
        )
    queue = api.expect(200, "GET", f"{TRADING}/ops/metrics", token=token).get("queue") or {}
    log(
        f"load runs left to the worker: {queue.get('queued')} queued, {queue.get('running')} "
        f"running (oldest queued {queue.get('oldest_queued_seconds')}s)"
    )


def live_check() -> None:
    api = Api(_setting("QS_LIVE_BASE_URL"))
    env_id = _setting("QS_LIVE_ENV_ID")
    username = _setting("QS_LIVE_USERNAME")
    password = _setting("QS_LIVE_PASSWORD")
    viewer = os.environ.get("QS_LIVE_VIEWER_USERNAME", "")
    timeout = float(_setting("QS_LIVE_TIMEOUT_SECONDS", "180"))
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    name = f"live check {stamp} {uuid.uuid4().hex[:8]}"

    log(f"against {api.base_url}, demo environment {env_id}")
    wait_until_ready(api)
    api.expect(
        401,
        "POST",
        f"{TRADING}/strategies",
        body={"name": name, "kind": "buy_and_hold", "params": {}},
    )
    log("unauthenticated POST /strategies is refused (401)")

    token = sign_in(api, username, password)
    log(f"signed in as {username}")
    strategy = api.expect(
        201,
        "POST",
        f"{TRADING}/strategies",
        token=token,
        body={"name": name, "kind": "buy_and_hold", "params": {}},
    )
    portfolio = api.expect(
        201,
        "POST",
        f"{TRADING}/portfolios",
        token=token,
        body={
            "name": name,
            "strategy_id": strategy["id"],
            "initial_capital": "10000",
            "replay_environment_id": env_id,
        },
    )
    portfolio_id = portfolio["id"]
    base = f"{TRADING}/portfolios/{portfolio_id}"
    log(f"strategy {strategy['id']}, portfolio {portfolio_id} ({name})")

    key = {"Idempotency-Key": f"live-check-{uuid.uuid4()}"}
    first = api.expect(202, "POST", f"{base}/runs", token=token, headers=key)
    again = api.expect(202, "POST", f"{base}/runs", token=token, headers=key)
    job_id = first["job_id"]
    if again["job_id"] != job_id or first.get("created") is not True or again.get("created"):
        raise LiveCheckFailed(
            f"the repeated submit is not the same job: {_short(first)} then {_short(again)}"
        )
    log(f"run submitted as job {job_id}; the repeated submit returned the same job")
    run_path = f"{base}/runs/{job_id}"
    check_one_active_run(api, token, base, run_path, job_id)

    viewer_token: str | None = None
    if viewer:
        viewer_token = sign_in(api, viewer, password)
        api.expect(200, "GET", run_path, token=viewer_token)
        api.expect(403, "POST", f"{base}/runs", token=viewer_token, headers=key)
        log(f"{viewer} may read the run but not start one (403)")
    quant = os.environ.get("QS_LIVE_QUANT_USERNAME", "")
    if quant:
        quant_token = sign_in(api, quant, password)
        api.expect(
            403,
            "PUT",
            f"{TRADING}/strategies/{strategy['id']}",
            token=quant_token,
            body={"name": f"{name} edited", "kind": "buy_and_hold", "params": {}},
        )
        log(f"{quant} may not edit {username}'s strategy (403)")

    run = wait_for_run(api, token, run_path, timeout)
    result = run.get("result") or {}
    final_hash, final_seq = result.get("final_hash"), result.get("final_seq")
    if not isinstance(final_hash, str) or not isinstance(final_seq, int):
        raise LiveCheckFailed(f"the run succeeded without a final hash and seq: {_short(result)}")

    events = all_events(api, token, f"{base}/events")
    check_chain(events, final_hash, final_seq)
    reloaded = api.expect(200, "GET", base, token=token)
    if reloaded.get("source_fingerprint") != result.get("source_fingerprint"):
        raise LiveCheckFailed(
            f"the portfolio's source fingerprint {reloaded.get('source_fingerprint')} is not "
            f"the run's {result.get('source_fingerprint')}"
        )
    check_projections(api, token, base, events, result)
    check_ops_metrics(api, token, viewer_token)
    j2_http, j2_file = (
        os.environ.get("QS_LIVE_J2_HTTP_ENV_ID", ""),
        os.environ.get("QS_LIVE_J2_FILE_ENV_ID", ""),
    )
    if j2_http and j2_file:
        check_j2(api, token, j2_http, j2_file, name)
    if os.environ.get("QS_LIVE_REAL_FEED", ""):
        check_real_feed(api, token, name)
        check_simulation_path(api, token, name)
        check_ensemble(api, token, name)
    benchmark = os.environ.get("QS_LIVE_BENCHMARK_ENV_ID", "")
    if benchmark:
        run_benchmark(api, token, benchmark, name)
    # Last: nothing after it waits behind the runs it queues
    if os.environ.get("QS_LIVE_LOAD", ""):
        run_load(api, token, env_id, base)

    log("passed")
    log(f"  portfolio    {portfolio_id}")
    log(f"  job          {job_id}")
    log(f"  events       {len(events)} (seq 1..{final_seq}, chain intact)")
    log(f"  final value  {result.get('final_value')}")
    log(f"  final hash   {final_hash}")


def main(argv: Sequence[str]) -> int:
    if list(argv) == ["--self-test"]:
        import doctest

        failures, tests = doctest.testmod()
        print(f"self-test: {tests - failures}/{tests} examples passed")
        return 1 if failures or not tests else 0
    try:
        live_check()
    except LiveCheckFailed as error:
        print(f"trading live check FAILED: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
