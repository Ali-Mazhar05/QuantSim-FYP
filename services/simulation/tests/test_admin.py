"""The queue depth an operator reads (B-NFR-13): counts per kind, the oldest wait, expired leases,
recent job durations, and who may read it."""

import uuid
from typing import Any

import pytest
from sqlalchemy import text

from qs_template.auth import Role
from tests.auth_support import bearer, make_token
from tests.run_support import RunWorld, run_body
from tests.test_runs import complete, submit

pytestmark = pytest.mark.db
QUEUE = "/api/simulation/admin/queue"


async def read(w: RunWorld, role: Role = Role.ADMIN) -> dict[str, Any]:
    response = await w.client.get(QUEUE, headers=bearer(make_token(role)))
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_an_empty_queue_is_zero_everywhere(run_world: RunWorld) -> None:
    assert await read(run_world) == {"queued": 0, "running": 0, "kinds": []}


NO_DURATIONS = {
    "window_hours": 24.0,
    "count": 0,
    "p50_seconds": None,
    "p95_seconds": None,
    "max_seconds": None,
}


async def test_a_finished_run_is_timed(run_world: RunWorld) -> None:
    basket = await run_world.basket(2)
    await complete(run_world, run_body(basket, n_paths=30, n_steps=3))
    [monte_carlo] = [k for k in (await read(run_world))["kinds"] if k["kind"] == "monte_carlo"]
    timed = monte_carlo["durations"]
    assert timed["count"] == 1 and timed["window_hours"] == 24.0
    assert 0 <= timed["p50_seconds"] == timed["p95_seconds"] == timed["max_seconds"] < 60


async def test_durations_are_the_p50_and_p95_of_the_last_day_per_kind(
    run_world: RunWorld,
) -> None:
    # twenty finished jobs of 1..20 s today, one of 500 s two days ago, one still running
    async with run_world.database.transaction() as session:
        for seconds in range(1, 21):
            await session.execute(
                text(
                    "INSERT INTO job (id, kind, idempotency_key, status, progress, started_at,"
                    " finished_at) VALUES (:i, 'calibrate', :k, :s, 1, now() - make_interval("
                    "secs => :d), now())"
                ),
                {
                    "i": uuid.uuid4(),
                    "k": f"timed-{seconds}",
                    "s": "failed" if seconds == 20 else "succeeded",
                    "d": float(seconds),
                },
            )
        await session.execute(
            text(
                "INSERT INTO job (id, kind, idempotency_key, status, progress, started_at,"
                " finished_at) VALUES (:i, 'calibrate', 'old', 'succeeded', 1,"
                " now() - interval '2 days' - interval '500 seconds', now() - interval '2 days')"
            ),
            {"i": uuid.uuid4()},
        )
        await session.execute(
            text(
                "INSERT INTO job (id, kind, idempotency_key, status, started_at)"
                " VALUES (:i, 'calibrate', 'busy', 'running', now())"
            ),
            {"i": uuid.uuid4()},
        )
    [calibrate] = (await read(run_world))["kinds"]
    timed = calibrate["durations"]
    assert timed["count"] == 20  # the old job and the running one are not counted
    assert timed["p50_seconds"] == pytest.approx(10.5, abs=0.01)
    assert timed["p95_seconds"] == pytest.approx(19.05, abs=0.01)
    assert timed["max_seconds"] == pytest.approx(20.0, abs=0.01)


async def test_a_kind_with_nothing_finished_recently_has_empty_durations(
    run_world: RunWorld,
) -> None:
    basket = await run_world.basket(2)
    await submit(run_world, run_body(basket, n_paths=30, n_steps=3))
    [monte_carlo] = (await read(run_world))["kinds"]
    assert monte_carlo["durations"] == NO_DURATIONS


async def test_it_counts_each_kind_by_state_and_times_the_oldest_wait(run_world: RunWorld) -> None:
    basket = await run_world.basket(2)
    await complete(run_world, run_body(basket, n_paths=30, n_steps=3))
    await submit(run_world, run_body(basket, seed=9, n_paths=30, n_steps=3))
    body = await read(run_world)
    assert (body["queued"], body["running"]) == (1, 0)
    [monte_carlo] = [k for k in body["kinds"] if k["kind"] == "monte_carlo"]
    assert (monte_carlo["queued"], monte_carlo["succeeded"], monte_carlo["failed"]) == (1, 1, 0)
    assert monte_carlo["oldest_queued_seconds"] >= 0
    assert monte_carlo["expired_leases"] == 0


async def test_a_job_whose_worker_died_shows_as_an_expired_lease(run_world: RunWorld) -> None:
    basket = await run_world.basket(2)
    queued = await submit(run_world, run_body(basket, n_paths=30, n_steps=3))
    async with run_world.database.transaction() as session:
        await session.execute(
            text(
                "UPDATE job SET status = 'running', lease_owner = 'dead-worker',"
                " lease_expires_at = now() - interval '1 minute' WHERE id = :i"
            ),
            {"i": uuid.UUID(queued["id"])},
        )
    body = await read(run_world)
    assert (body["queued"], body["running"]) == (0, 1)
    [kind] = body["kinds"]
    assert kind["expired_leases"] == 1


@pytest.mark.parametrize("role", [Role.VIEWER, Role.ANALYST, Role.QUANT])
async def test_only_an_administrator_reads_it(run_world: RunWorld, role: Role) -> None:
    response = await run_world.client.get(QUEUE, headers=bearer(make_token(role)))
    assert response.status_code == 403


async def test_anonymous_and_forged_callers_are_refused(run_world: RunWorld) -> None:
    assert (await run_world.client.get(QUEUE)).status_code == 401
    forged = bearer(make_token(Role.ADMIN, forged=True))
    assert (await run_world.client.get(QUEUE, headers=forged)).status_code == 401
