"""Latency at the 95th percentile over at least 50 requests, in process (B-NFR-01, B-NFR-02):
run and calibration submits answer 202 in under 800 ms; the run with its statistics, its
quantiles, the run list and a page of path ticks (stored and regenerated) in under 2 s. The real
routes, queue, worker and a migrated database; ``studies/load_check.py`` measures the same on a
deployed environment."""

import time
import uuid
from collections.abc import Awaitable, Callable

import httpx
import numpy as np
import pytest
from sqlalchemy import text

from qs_template.auth import Role
from tests.auth_support import bearer, make_token
from tests.run_support import RUNS, RunWorld, run_body
from tests.test_runs import complete

pytestmark = pytest.mark.db

CALIBRATIONS = "/api/simulation/calibrations"
REQUESTS = 50
SUBMIT_P95 = 0.8
READ_P95 = 2.0


async def p95_of(
    call: Callable[[], Awaitable[httpx.Response]], expect: int, n: int = REQUESTS
) -> float:
    """Seconds at the 95th percentile of ``n`` calls, each answering ``expect``."""
    times: list[float] = []
    for _ in range(n):
        began = time.perf_counter()
        response = await call()
        times.append(time.perf_counter() - began)
        assert response.status_code == expect, response.text
    return float(np.percentile(times, 95))


async def test_run_submits_answer_within_800_ms_at_the_95th_percentile(
    run_world: RunWorld,
) -> None:
    body = run_body(await run_world.basket(3), n_paths=20, n_steps=1)
    headers = bearer(make_token(Role.QUANT))
    p95 = await p95_of(lambda: run_world.client.post(RUNS, json=body, headers=headers), 202)
    assert p95 < SUBMIT_P95, f"run submit p95 {p95:.3f}s"
    assert len(await run_world.sql("SELECT 1 FROM run")) == REQUESTS


async def test_calibration_submits_answer_within_800_ms_at_the_95th_percentile(
    run_world: RunWorld,
) -> None:
    headers = bearer(make_token(Role.QUANT))
    body = {
        "instrument_id": str(uuid.uuid4()),
        "model": "gbm",
        "window_start": "2019-01-02",  # about 500 sessions: past any history check at submit
        "window_end": "2020-12-31",
    }
    p95 = await p95_of(lambda: run_world.client.post(CALIBRATIONS, json=body, headers=headers), 202)
    assert p95 < SUBMIT_P95, f"calibration submit p95 {p95:.3f}s"
    jobs = await run_world.sql("SELECT 1 FROM job WHERE kind = 'calibrate'")
    assert len(jobs) == REQUESTS


async def test_reads_answer_within_2_s_at_the_95th_percentile(run_world: RunWorld) -> None:
    basket = await run_world.basket(3)
    for seed in (1, 2, 3):  # a list with more than one run in it
        await complete(run_world, run_body(basket, n_paths=50, n_steps=10, seed=seed))
    done = await complete(run_world, run_body(basket, n_paths=1000, n_steps=252))
    assert done["status"] == "completed" and done["storage_mode"] == "full"
    assert len(done["statistics"]) == 3
    url = f"{RUNS}/{done['id']}"
    headers = bearer(make_token(Role.VIEWER))
    path = done["median_path_index"]

    def get(target: str, **params: int) -> Callable[[], Awaitable[httpx.Response]]:
        return lambda: run_world.client.get(target, params=params, headers=headers)

    results = {
        "statistics": await p95_of(get(url), 200),
        "quantiles": await p95_of(get(f"{url}/quantiles"), 200),
        "runs list": await p95_of(get(RUNS, limit=50), 200),
        "stored ticks": await p95_of(get(f"{url}/ticks", path=path, limit=500), 200),
    }
    async with run_world.database.transaction() as session:  # now as a large run: regenerated
        await session.execute(
            text("UPDATE run SET storage_mode = 'quantiles' WHERE id = :r"),
            {"r": uuid.UUID(done["id"])},
        )
    results["regenerated ticks"] = await p95_of(get(f"{url}/ticks", path=path, limit=500), 200)
    slow = {name: round(p95, 3) for name, p95 in results.items() if p95 >= READ_P95}
    assert not slow, f"p95 over {READ_P95}s: {slow}"
