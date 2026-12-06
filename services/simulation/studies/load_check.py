"""Load check of the simulation API on a deployed environment (B-NFR-01, B-NFR-02).

    cd services/simulation
    QS_USERNAME=test.quant QS_PASSWORD=... uv run --frozen python -m studies.load_check \\
        --base-url <apiBaseUrl> [--submits 50] [--reads 100] [--concurrency 10]

It signs in through the gateway (``POST /api/platform/auth/login``, as the frontend does), finds a
converged calibration and a completed run, then sends, ``--concurrency`` at a time:

* ``--submits`` run submits (small runs: 20 paths x 5 steps, so the workers are not swamped) and as
  many calibration submits (GBM over 2019-2023, long enough for any check) — target: 202 in under
  800 ms at the 95th percentile (B-NFR-01);
* ``--reads`` reads of each of: the run with its statistics, its quantiles, the run list and one
  page of path ticks — target: under 2 s at the 95th percentile (B-NFR-02).

It prints n, p50, p95 (nearest rank, as the live checks) and PASS or FAIL per endpoint, and exits 1
when any endpoint misses its target or answers an unexpected status. The credentials come from
QS_USERNAME and QS_PASSWORD and are never printed; neither is the base URL (often a temporary tunnel
address).
"""

import argparse
import asyncio
import math
import os
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, TextIO

import httpx

LOGIN = "/api/platform/auth/login"
SIMULATION = "/api/simulation"
SUBMIT_TARGET = 0.8  # seconds, B-NFR-01
READ_TARGET = 2.0  # seconds, B-NFR-02
TIMEOUT = 30.0
CALIBRATION_WINDOW = ("2019-01-02", "2023-12-29")


class LoadCheckError(Exception):
    """The check cannot run (no sign-in, nothing to read)."""


def percentile(values: Sequence[float], share: float) -> float:
    """Nearest-rank percentile: the smallest value with at least ``share`` of the values at or
    below it."""
    if not values:
        raise ValueError("no values")
    ordered = sorted(values)
    rank = max(1, math.ceil(round(len(ordered) * share, 9)))
    return ordered[min(rank, len(ordered)) - 1]


@dataclass
class Endpoint:
    name: str
    target: float
    expect: int
    seconds: list[float] = field(default_factory=list)
    unexpected: dict[int, int] = field(default_factory=dict)

    def record(self, seconds: float, status: int) -> None:
        if status == self.expect:
            self.seconds.append(seconds)
        else:
            self.unexpected[status] = self.unexpected.get(status, 0) + 1

    @property
    def passed(self) -> bool:
        return (
            bool(self.seconds)
            and not self.unexpected
            and percentile(self.seconds, 0.95) < self.target
        )

    def line(self) -> str:
        if self.seconds:
            p50 = f"{percentile(self.seconds, 0.50) * 1000:8.0f}"
            p95 = f"{percentile(self.seconds, 0.95) * 1000:8.0f}"
        else:
            p50 = p95 = f"{'-':>8}"
        wrong = ", ".join(f"{n} x HTTP {s}" for s, n in sorted(self.unexpected.items()))
        verdict = "PASS" if self.passed else "FAIL"
        extra = f"  unexpected: {wrong}" if wrong else ""
        return (
            f"{self.name:<24}{len(self.seconds):>5}{p50}{p95}"
            f"{self.target * 1000:>9.0f}  {verdict}{extra}"
        )


HEADER = f"{'endpoint':<24}{'n':>5}{'p50 ms':>8}{'p95 ms':>8}{'target':>9}  result"


async def sign_in(client: httpx.AsyncClient, username: str, password: str) -> None:
    response = await client.post(LOGIN, json={"username": username, "password": password})
    if response.status_code != 200:
        raise LoadCheckError(f"sign-in failed with HTTP {response.status_code}")
    client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"


async def _json(client: httpx.AsyncClient, path: str, **params: Any) -> Any:
    response = await client.get(path, params=params)
    if response.status_code != 200:
        raise LoadCheckError(f"GET {path} answered HTTP {response.status_code}")
    return response.json()


@dataclass(frozen=True)
class Targets:
    """What the check reads and submits against."""

    instrument_id: str
    calibration_id: str
    model: str
    run_id: str
    path: int


async def discover(client: httpx.AsyncClient) -> Targets:
    calibrations = await _json(client, f"{SIMULATION}/calibrations", converged="true", limit=1)
    if not calibrations["items"]:
        raise LoadCheckError("no converged calibration to submit runs on; calibrate one first")
    fit = calibrations["items"][0]
    runs = await _json(client, f"{SIMULATION}/runs", status="completed", limit=1)
    if not runs["items"]:
        raise LoadCheckError("no completed run to read; run a simulation first")
    run = runs["items"][0]
    return Targets(
        instrument_id=fit["calibration"]["instrument_id"],
        calibration_id=fit["id"],
        model=fit["calibration"]["model"],
        run_id=run["id"],
        path=run.get("median_path_index") or 0,
    )


async def _timed(
    client: httpx.AsyncClient,
    endpoint: Endpoint,
    method: str,
    path: str,
    gate: asyncio.Semaphore,
    clock: Callable[[], float],
    **kwargs: Any,
) -> None:
    async with gate:
        began = clock()
        try:
            response = await client.request(method, path, **kwargs)
            status = response.status_code
        except httpx.TransportError:
            status = 0  # counted as unexpected: no answer at all
        endpoint.record(clock() - began, status)


async def check(
    client: httpx.AsyncClient,
    *,
    submits: int,
    reads: int,
    concurrency: int,
    clock: Callable[[], float] = time.perf_counter,
) -> list[Endpoint]:
    targets = await discover(client)
    gate = asyncio.Semaphore(concurrency)
    run_submit = Endpoint("POST /runs", SUBMIT_TARGET, 202)
    calibration_submit = Endpoint("POST /calibrations", SUBMIT_TARGET, 202)
    detail = Endpoint("GET /runs/{id}", READ_TARGET, 200)
    quantiles = Endpoint("GET /runs/{id}/quantiles", READ_TARGET, 200)
    listing = Endpoint("GET /runs", READ_TARGET, 200)
    ticks = Endpoint("GET /runs/{id}/ticks", READ_TARGET, 200)
    run_body = {
        "model": targets.model,
        "instruments": [
            {"instrument_id": targets.instrument_id, "calibration_id": targets.calibration_id}
        ],
        "n_paths": 20,
        "n_steps": 5,
    }
    calibration_body = {
        "instrument_id": targets.instrument_id,
        "model": "gbm",
        "window_start": CALIBRATION_WINDOW[0],
        "window_end": CALIBRATION_WINDOW[1],
    }
    run_url = f"{SIMULATION}/runs/{targets.run_id}"
    jobs = []
    for _ in range(submits):
        key = {"Idempotency-Key": f"load-check-{uuid.uuid4()}"}
        jobs.append(
            _timed(
                client,
                run_submit,
                "POST",
                f"{SIMULATION}/runs",
                gate,
                clock,
                json=run_body,
                headers=key,
            )
        )
        jobs.append(
            _timed(
                client,
                calibration_submit,
                "POST",
                f"{SIMULATION}/calibrations",
                gate,
                clock,
                json=calibration_body,
                headers=key,
            )
        )
    for _ in range(reads):
        jobs.append(_timed(client, detail, "GET", run_url, gate, clock))
        jobs.append(_timed(client, quantiles, "GET", f"{run_url}/quantiles", gate, clock))
        jobs.append(
            _timed(client, listing, "GET", f"{SIMULATION}/runs", gate, clock, params={"limit": 50})
        )
        jobs.append(
            _timed(
                client,
                ticks,
                "GET",
                f"{run_url}/ticks",
                gate,
                clock,
                params={"path": targets.path, "limit": 500},
            )
        )
    await asyncio.gather(*jobs)
    return [run_submit, calibration_submit, detail, quantiles, listing, ticks]


def report(endpoints: Sequence[Endpoint], out: TextIO) -> bool:
    print(HEADER, file=out)
    for endpoint in endpoints:
        print(endpoint.line(), file=out)
    passed = all(e.passed for e in endpoints)
    print("PASS" if passed else "FAIL", file=out)
    return passed


def parse(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0] if __doc__ else None)
    parser.add_argument("--base-url", required=True, help="the gateway, e.g. https://host")
    parser.add_argument("--submits", type=int, default=50, help="submits of each kind")
    parser.add_argument("--reads", type=int, default=100, help="reads of each kind")
    parser.add_argument("--concurrency", type=int, default=10, help="requests in flight")
    args = parser.parse_args(argv)
    if args.submits < 1 or args.reads < 1 or args.concurrency < 1:
        parser.error("--submits, --reads and --concurrency must be at least 1")
    return args


async def _main(
    args: argparse.Namespace,
    username: str,
    password: str,
    out: TextIO,
    transport: httpx.AsyncBaseTransport | None,
) -> int:
    async with httpx.AsyncClient(
        base_url=args.base_url, timeout=TIMEOUT, transport=transport
    ) as client:
        try:
            await sign_in(client, username, password)
            endpoints = await check(
                client, submits=args.submits, reads=args.reads, concurrency=args.concurrency
            )
        except LoadCheckError as error:
            print(f"load check could not run: {error}", file=out)
            return 2
    return 0 if report(endpoints, out) else 1


def main(
    argv: Sequence[str] | None = None,
    *,
    out: TextIO = sys.stdout,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    args = parse(argv)
    username, password = os.environ.get("QS_USERNAME"), os.environ.get("QS_PASSWORD")
    if not username or not password:
        print("set QS_USERNAME and QS_PASSWORD (a quant or admin account)", file=out)
        return 2
    return asyncio.run(_main(args, username, password, out, transport))


if __name__ == "__main__":
    raise SystemExit(main())
