"""Live check of the risk service's TDA API against a deployed environment (Lane C).

Run by ci/scripts/risk-live-check.sh (inside the pinned uv image); standard library only.
Through the gateway it:

 1. waits for /api/risk/ready; an unauthenticated POST /tda/analyses is refused (401), the
    viewer may not start an analysis (403) but may list them (200);
 2. resolves AAPL, MSFT, NVDA, AMZN, GOOGL, JPM, XOM and SPY through
    GET /api/market/instruments;
 3. as the analyst, starts an analysis of them over the last 18 months (window 60, step 5)
    with an Idempotency-Key, twice: both answers name the same analysis and job;
 4. polls the analysis every 2 s until it has succeeded (or fails on ``failed`` or after
    QS_LIVE_TIMEOUT_SECONDS), printing its progress;
 5. reads every window, then the distance matrix, persistence diagram, Betti curves and
    landscape of the last window that was analysed, and checks their shapes: an n x n
    symmetric distance with a zero diagonal, every death at or after its birth, a 200-point
    grid and 5 landscape levels;
 6. reads the scores: each is in [0, 100], or null with a reason;
 7. times 30 artifact reads, 30 score reads and 30 submits (a new Idempotency-Key each, the
    same 8 names over the analysis's last 120 sessions); once all three are timed it fails
    when any p95 is over its limit (C-NFR-06), naming every one: artifacts 800 ms, scores
    2 s, submits 800 ms. The 30 analyses are left to the worker, so each run leaves 31
    small analyses behind;
 8. prints one evidence line: windows, skipped, last score and the three p95s.

Settings, from the environment (the password is never printed):
  QS_LIVE_BASE_URL          the gateway, e.g. http://host.docker.internal:8081
  QS_LIVE_USERNAME          an account that may run TDA (analyst, quant or admin)
  QS_LIVE_PASSWORD
  QS_LIVE_VIEWER_USERNAME   optional: a viewer account for step 1 (same password); set it
                            empty to skip the viewer's part of step 1
  QS_LIVE_TIMEOUT_SECONDS   how long the analysis may take (default 300)

``python risk_live_check.py --self-test`` runs the percentile's and the checks' own examples.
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
from datetime import UTC, datetime, timedelta
from typing import Any

RISK = "/api/risk"
TDA = f"{RISK}/tda"
INSTRUMENTS = "/api/market/instruments"
LOGIN = "/api/platform/auth/login"
SYMBOLS = ("AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "JPM", "XOM", "SPY")
RANGE_DAYS = 548
"""The last 18 months."""
WINDOW_LENGTH = 60
STEP = 5
GRID_POINTS = 200
LEVELS = 5
TIMED_CALLS = 30
TIMED_SESSIONS = 120
TIMED_WINDOWS = (TIMED_SESSIONS - WINDOW_LENGTH) // STEP + 1
"""Submits are timed on the analysis's last 120 sessions: its last 13 windows of 60 every 5."""
ARTIFACTS = ("distance", "diagram", "betti", "landscape")
ARTIFACT_P95_LIMIT_SECONDS = 0.8
SCORES_P95_LIMIT_SECONDS = 2.0
SUBMIT_P95_LIMIT_SECONDS = 0.8
POLL_SECONDS = 2.0
PROGRESS_EVERY_SECONDS = 15.0
PAGE_SIZE = 1000
MAX_PAGES = 100


class LiveCheckFailed(Exception):
    """A check did not hold; the message says which."""


def log(message: str) -> None:
    stamp = datetime.now(UTC).strftime("%H:%M:%S")
    print(f"[{stamp}] risk live check: {message}", flush=True)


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
            status, body = api.call("GET", f"{RISK}/ready")
        except LiveCheckFailed as error:
            status, body = 0, str(error)
        if status == 200:
            return
        if time.monotonic() > deadline:
            raise LiveCheckFailed(f"{RISK}/ready is not ready: {status} {_short(body)}")
        time.sleep(POLL_SECONDS)


def percentile(values: Sequence[float], share: float) -> float:
    """Nearest-rank percentile: the smallest value with at least ``share`` of the values at
    or below it.

    >>> latencies = [float(n) for n in range(1, 101)]
    >>> percentile(latencies, 0.95), percentile(latencies, 0.5), percentile(latencies, 1.0)
    (95.0, 50.0, 100.0)
    >>> percentile([0.3, 0.1, 0.2], 0.5)
    0.2
    >>> percentile([float(n) for n in range(1, 31)], 0.95)
    29.0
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


def timed_call(api: Api, status: int, method: str, path: str, **kwargs: Any) -> tuple[float, Any]:
    """Seconds the call took and its body; any status other than ``status`` fails."""
    started = time.perf_counter()
    got, body = api.call(method, path, **kwargs)
    elapsed = time.perf_counter() - started
    if got != status:
        raise LiveCheckFailed(f"{method} {path} answered {got}, expected {status}: {_short(body)}")
    return elapsed, body


def check_distance(body: Mapping[str, Any], symbols: Sequence[str]) -> int:
    """An n x n symmetric distance matrix with a zero diagonal, over the window's symbols;
    returns n.

    >>> check_distance({"symbols": ["A", "B"], "distance": [[0.0, 0.8], [0.8, 0.0]]}, ["A", "B"])
    2
    >>> check_distance({"symbols": ["A", "B"], "distance": [[0.0, 0.8], [0.7, 0.0]]}, ["A", "B"])
    Traceback (most recent call last):
    ...
    LiveCheckFailed: the distance matrix is not symmetric at (0, 1)
    >>> check_distance({"symbols": ["A", "B"], "distance": [[0.1, 0.8], [0.8, 0.0]]}, ["A", "B"])
    Traceback (most recent call last):
    ...
    LiveCheckFailed: the distance matrix has 0.1 on its diagonal at 0
    >>> check_distance({"symbols": ["A", "B"], "distance": [[0.0, 0.8]]}, ["A", "B"])
    Traceback (most recent call last):
    ...
    LiveCheckFailed: the distance matrix is not 2 x 2
    """
    n = len(symbols)
    if list(body.get("symbols") or []) != list(symbols):
        raise LiveCheckFailed(
            f"the distance matrix's symbols {body.get('symbols')} are not the window's {symbols}"
        )
    matrix = body.get("distance")
    if not isinstance(matrix, list) or len(matrix) != n or any(len(row) != n for row in matrix):
        raise LiveCheckFailed(f"the distance matrix is not {n} x {n}")
    for i in range(n):
        if matrix[i][i] != 0:
            raise LiveCheckFailed(f"the distance matrix has {matrix[i][i]} on its diagonal at {i}")
        for j in range(i + 1, n):
            if matrix[i][j] != matrix[j][i]:
                raise LiveCheckFailed(f"the distance matrix is not symmetric at ({i}, {j})")
    return n


def check_diagram(body: Mapping[str, Any], n: int) -> None:
    """Every [birth, death] pair dies at or after its birth; n assets merge n - 1 times.

    >>> check_diagram({"h0": [[0.0, 0.4]], "h1": [[0.6, 0.7]], "h0_essential": 1}, 2)
    >>> check_diagram({"h0": [[0.0, 0.4]], "h1": [[0.7, 0.6]], "h0_essential": 1}, 2)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: h1 pair 0 dies at 0.6 before its birth at 0.7
    >>> check_diagram({"h0": [], "h1": [], "h0_essential": 1}, 2)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: h0 has 0 pairs, expected 1 for 2 assets
    """
    for dim in ("h0", "h1"):
        for index, (birth, death) in enumerate(body.get(dim) or []):
            if death < birth:
                raise LiveCheckFailed(
                    f"{dim} pair {index} dies at {death} before its birth at {birth}"
                )
    if len(body.get("h0") or []) != n - 1:
        raise LiveCheckFailed(
            f"h0 has {len(body.get('h0') or [])} pairs, expected {n - 1} for {n} assets"
        )
    if body.get("h0_essential") != 1:
        raise LiveCheckFailed(f"h0_essential is {body.get('h0_essential')}, expected 1")


def check_curves(betti: Mapping[str, Any], landscape: Mapping[str, Any]) -> None:
    """Betti curves and landscape levels on a 200-point grid, with 5 levels.

    >>> grid = [0.0] * 200
    >>> check_curves({"grid": grid, "beta0": grid, "beta1": grid},
    ...              {"grid": grid, "levels": [grid] * 5})
    >>> check_curves({"grid": grid[:10], "beta0": grid, "beta1": grid},
    ...              {"grid": grid, "levels": [grid] * 5})
    Traceback (most recent call last):
    ...
    LiveCheckFailed: the Betti grid has 10 points, expected 200
    >>> check_curves({"grid": grid, "beta0": grid, "beta1": grid},
    ...              {"grid": grid, "levels": [grid] * 4})
    Traceback (most recent call last):
    ...
    LiveCheckFailed: the landscape has 4 levels, expected 5
    """
    for name, body in (("Betti", betti), ("landscape", landscape)):
        points = len(body.get("grid") or [])
        if points != GRID_POINTS:
            raise LiveCheckFailed(f"the {name} grid has {points} points, expected {GRID_POINTS}")
    for curve in ("beta0", "beta1"):
        if len(betti.get(curve) or []) != GRID_POINTS:
            raise LiveCheckFailed(f"{curve} does not have {GRID_POINTS} values")
    levels = landscape.get("levels") or []
    if len(levels) != LEVELS:
        raise LiveCheckFailed(f"the landscape has {len(levels)} levels, expected {LEVELS}")
    if any(len(level) != GRID_POINTS for level in levels):
        raise LiveCheckFailed(f"a landscape level does not have {GRID_POINTS} values")


def check_scores(scores: Sequence[Mapping[str, Any]], windows: int) -> None:
    """One score per window, each in [0, 100], or null with a reason.

    >>> check_scores([{"score": 91.2, "reason": None},
    ...               {"score": None, "reason": "insufficient history"}], 2)
    >>> check_scores([{"score": 100.5, "reason": None}], 1)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: score 0 is 100.5, outside [0, 100]
    >>> check_scores([{"score": None, "reason": ""}], 1)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: score 0 is null without a reason
    >>> check_scores([], 1)
    Traceback (most recent call last):
    ...
    LiveCheckFailed: 0 scores for 1 windows
    """
    if len(scores) != windows:
        raise LiveCheckFailed(f"{len(scores)} scores for {windows} windows")
    for index, entry in enumerate(scores):
        value = entry.get("score")
        if value is None:
            if not entry.get("reason"):
                raise LiveCheckFailed(f"score {index} is null without a reason")
        elif not 0 <= value <= 100:
            raise LiveCheckFailed(f"score {index} is {value}, outside [0, 100]")


def resolve(api: Api, token: str, symbols: Sequence[str]) -> list[str]:
    """The ids of ``symbols``, in order, among the market's active instruments."""
    listed = api.expect(200, "GET", INSTRUMENTS, token=token, params={"status": "active"})
    ids = {item["symbol"]: item["id"] for item in listed if isinstance(item, dict)}
    missing = [s for s in symbols if s not in ids]
    if missing:
        raise LiveCheckFailed(f"the market has no active instrument for {', '.join(missing)}")
    return [ids[s] for s in symbols]


def wait_for_analysis(api: Api, token: str, path: str, timeout: float) -> dict[str, Any]:
    started = time.monotonic()
    last_report = -PROGRESS_EVERY_SECONDS
    last_state: tuple[object, object] | None = None
    while True:
        analysis = api.expect(200, "GET", path, token=token)
        state = (analysis.get("status"), analysis.get("windows_done"))
        # windows_total is null until the job has counted the windows
        total = analysis.get("windows_total") or "?"
        elapsed = time.monotonic() - started
        if state != last_state or elapsed - last_report >= PROGRESS_EVERY_SECONDS:
            log(
                f"analysis {analysis['status']}, {analysis.get('windows_done')} of {total} "
                f"windows, {elapsed:.0f}s"
            )
            last_state, last_report = state, elapsed
        if analysis["status"] == "succeeded":
            return dict(analysis)
        if analysis["status"] == "failed":
            raise LiveCheckFailed(f"the analysis failed: {analysis.get('failure_reason')}")
        if elapsed > timeout:
            raise LiveCheckFailed(
                f"the analysis did not finish in {timeout:.0f}s: {analysis['status']}, "
                f"{analysis.get('windows_done')} of {total} windows"
            )
        time.sleep(POLL_SECONDS)


def all_windows(api: Api, token: str, path: str) -> list[dict[str, Any]]:
    windows: list[dict[str, Any]] = []
    cursor: str | None = None
    for _ in range(MAX_PAGES):
        params: dict[str, object] = {"limit": PAGE_SIZE}
        if cursor:
            params["cursor"] = cursor
        page = api.expect(200, "GET", path, token=token, params=params)
        windows.extend(page["items"])
        cursor = page.get("next_cursor")
        if not cursor:
            return windows
    raise LiveCheckFailed(f"more than {MAX_PAGES} pages of windows")


def timed(label: str, calls: Sequence[Callable[[], float]], limit: float) -> float:
    """Runs the calls one after the other, logs p50/p95 against ``limit`` seconds and
    returns the p95; over_limits() judges them all together."""
    seconds = [call() for call in calls]
    p95 = percentile(seconds, 0.95)
    over = " OVER" if p95 > limit else ""
    limit_ms = f"{limit * 1000:.0f} ms"
    log(f"{label}: {len(seconds)} calls, {latency_summary(seconds)} (limit {limit_ms}){over}")
    return p95


def over_limits(timings: Sequence[tuple[str, float, float]]) -> list[str]:
    """One message per (label, p95, limit) whose p95 is over its limit, in seconds.

    >>> over_limits([("artifact reads", 0.9, 0.8), ("score reads", 1.5, 2.0)])
    ['artifact reads p95 is 900 ms, over 800 ms']
    >>> over_limits([("submits", 0.8, 0.8)])
    []
    """
    return [
        f"{label} p95 is {p95 * 1000:.0f} ms, over {limit * 1000:.0f} ms"
        for label, p95, limit in timings
        if p95 > limit
    ]


def live_check() -> None:
    api = Api(_setting("QS_LIVE_BASE_URL"))
    username = _setting("QS_LIVE_USERNAME")
    viewer = os.environ.get("QS_LIVE_VIEWER_USERNAME", "")
    password = _setting("QS_LIVE_PASSWORD")
    timeout = float(_setting("QS_LIVE_TIMEOUT_SECONDS", "300"))

    # 1. Roles
    wait_until_ready(api)
    probe = {
        "instrument_ids": [str(uuid.uuid4()) for _ in SYMBOLS],
        "start": "2025-01-02",
        "end": "2025-06-30",
    }
    probe_key = {"Idempotency-Key": f"risk-live-check-probe-{uuid.uuid4()}"}
    api.expect(401, "POST", f"{TDA}/analyses", body=probe, headers=probe_key)
    if viewer:
        viewer_token = sign_in(api, viewer, password)
        api.expect(
            403, "POST", f"{TDA}/analyses", token=viewer_token, body=probe, headers=probe_key
        )
        api.expect(200, "GET", f"{TDA}/analyses", token=viewer_token, params={"limit": 1})
        log(f"no token is refused (401); {viewer} may list analyses but not start one (403)")
    else:
        log("no token is refused (401); no viewer account given, its checks are skipped")

    # 2. The basket
    token = sign_in(api, username, password)
    ids = resolve(api, token, SYMBOLS)
    log(f"resolved {', '.join(SYMBOLS)}")

    # 3. Start, twice with one key
    end = datetime.now(UTC).date()
    start = end - timedelta(days=RANGE_DAYS)
    body = {
        "instrument_ids": ids,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "window_length": WINDOW_LENGTH,
        "step": STEP,
    }
    key = {"Idempotency-Key": f"risk-live-check-{uuid.uuid4()}"}
    first = api.expect(202, "POST", f"{TDA}/analyses", token=token, body=body, headers=key)
    again = api.expect(202, "POST", f"{TDA}/analyses", token=token, body=body, headers=key)
    if (again.get("id"), again.get("job_id")) != (first.get("id"), first.get("job_id")):
        raise LiveCheckFailed(
            f"the repeated submit is not the same analysis: {_short(first)} then {_short(again)}"
        )
    analysis_id = first["id"]
    base = f"{TDA}/analyses/{analysis_id}"
    log(
        f"analysis {analysis_id} of {start} to {end} ({WINDOW_LENGTH}/{STEP}) started as job "
        f"{first.get('job_id')}; the repeated submit returned the same analysis"
    )

    # 4. Wait
    analysis = wait_for_analysis(api, token, base, timeout)

    # 5. Windows and the artifacts of the last analysed one
    windows = all_windows(api, token, f"{base}/windows")
    if len(windows) != analysis.get("windows_total"):
        raise LiveCheckFailed(
            f"{len(windows)} windows listed, the analysis has {analysis.get('windows_total')}"
        )
    analysed = [w for w in windows if w.get("skipped_reason") is None]
    if not analysed:
        raise LiveCheckFailed(f"every one of the {len(windows)} windows was skipped")
    last = analysed[-1]
    window_path = f"{base}/windows/{last['id']}"
    read = {
        name: api.expect(200, "GET", f"{window_path}/{name}", token=token) for name in ARTIFACTS
    }
    n = check_distance(read["distance"], last["symbols"])
    check_diagram(read["diagram"], n)
    check_curves(read["betti"], read["landscape"])
    log(
        f"{len(windows)} windows, {len(windows) - len(analysed)} skipped; window {last['seq']} "
        f"({last['start']} to {last['end']}, {n} assets): distance, diagram, Betti curves and "
        "landscape have the expected shapes"
    )

    # 6. Scores
    scores = api.expect(200, "GET", f"{base}/scores", token=token)
    check_scores(scores, len(windows))
    last_score = scores[-1]["score"] if scores else None
    scored = sum(1 for s in scores if s["score"] is not None)
    log(f"{len(scores)} scores, {scored} with a value in [0, 100], the rest null with a reason")

    # 7. Timings (C-NFR-06); the submits last, as they queue work for the worker
    if len(windows) < TIMED_WINDOWS:
        raise LiveCheckFailed(
            f"{len(windows)} windows, fewer than the {TIMED_WINDOWS} the submits are timed on"
        )
    span = windows[-TIMED_WINDOWS:]
    timed_body = {**body, "start": span[0]["start"], "end": span[-1]["end"]}

    def artifact(i: int) -> Callable[[], float]:
        path = f"{window_path}/{ARTIFACTS[i % len(ARTIFACTS)]}"
        return lambda: timed_call(api, 200, "GET", path, token=token)[0]

    def score_read() -> float:
        return timed_call(api, 200, "GET", f"{base}/scores", token=token)[0]

    def submit() -> float:
        headers = {"Idempotency-Key": f"risk-live-check-load-{uuid.uuid4()}"}
        return timed_call(
            api, 202, "POST", f"{TDA}/analyses", token=token, body=timed_body, headers=headers
        )[0]

    artifact_p95 = timed(
        "artifact reads",
        [artifact(i) for i in range(TIMED_CALLS)],
        ARTIFACT_P95_LIMIT_SECONDS,
    )
    scores_p95 = timed("score reads", [score_read] * TIMED_CALLS, SCORES_P95_LIMIT_SECONDS)
    submit_p95 = timed(
        f"submits ({timed_body['start']} to {timed_body['end']})",
        [submit] * TIMED_CALLS,
        SUBMIT_P95_LIMIT_SECONDS,
    )
    over = over_limits(
        [
            ("artifact reads", artifact_p95, ARTIFACT_P95_LIMIT_SECONDS),
            ("score reads", scores_p95, SCORES_P95_LIMIT_SECONDS),
            ("submits", submit_p95, SUBMIT_P95_LIMIT_SECONDS),
        ]
    )
    if over:
        raise LiveCheckFailed(f"{'; '.join(over)} (C-NFR-06)")

    # 8. Evidence
    counts = analysis.get("counts") or {}
    log("passed")
    log(
        f"evidence: analysis {analysis_id}, windows {len(windows)}, skipped "
        f"{counts.get('skipped')}, last score {last_score}, p95 artifact "
        f"{artifact_p95 * 1000:.0f} ms, scores {scores_p95 * 1000:.0f} ms, submit "
        f"{submit_p95 * 1000:.0f} ms (C-NFR-06)"
    )


def main(argv: Sequence[str]) -> int:
    if list(argv) == ["--self-test"]:
        import doctest

        failures, tests = doctest.testmod()
        print(f"self-test: {tests - failures}/{tests} examples passed")
        return 1 if failures or not tests else 0
    try:
        live_check()
    except LiveCheckFailed as error:
        print(f"risk live check FAILED: {error}", file=sys.stderr, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
