"""B-FR-13 against K6 itself: the VaR95 and CVaR95 the real pipeline stores equal
``qs_quant.metrics.var_cvar`` computed directly on the same terminal returns R = S_T / S_0 - 1.

The run is made with the risk adapter production uses (``default_risk``, which picks K6 when it is
installed), and the reference is K6's own function called here, not ``ReferenceRisk``. The first
test drives the pipeline's generation step with no database; the second runs the whole job
(queue, worker, storage) and reads the stored NUMERIC values back."""

import uuid
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from qs_simulation.adapters.risk import QuantRisk, default_risk
from qs_simulation.composition import Dependencies, build_handlers
from qs_simulation.domain.runs import ALPHA, to_statistic
from qs_simulation.runs import Progress, RunInstrument, generate_run, regenerate
from qs_template.jobs import Worker
from tests.run_support import RunWorld, run_body
from tests.test_runs import poll, submit

metrics = pytest.importorskip("qs_quant.metrics", reason="K6 (qs_quant.metrics) is not installed")


def k6(terminal: np.ndarray, s0: float) -> tuple[Decimal, Decimal]:
    """K6 on the run's returns, rounded the way every statistic is stored."""
    var, cvar = metrics.var_cvar(terminal / s0 - 1.0, 0.95)
    return to_statistic(float(var)), to_statistic(float(cvar))


class SilentProgress(Progress):
    """Progress that records nothing (no database in the first test)."""

    def __init__(self) -> None:
        pass

    async def at(self, fraction: float) -> None:
        return None


def test_production_picks_k6() -> None:
    assert ALPHA == 0.95
    risk = default_risk()
    assert isinstance(risk, QuantRisk) and risk.available


async def test_the_generation_step_stores_k6_statistics() -> None:
    s0 = [Decimal("187.1234500000"), Decimal("402.5000000000"), Decimal("55.0100000000")]
    members = [RunInstrument(uuid.uuid4(), uuid.uuid4()) for _ in s0]
    row = SimpleNamespace(model="gbm", n_paths=1000, n_steps=63, seed=42, storage_mode="full")
    correlation = np.array([[1.0, 0.6, 0.2], [0.6, 1.0, 0.3], [0.2, 0.3, 1.0]])
    params = {
        "mu": np.array([0.08, 0.12, -0.02]),
        "sigma": np.array([0.25, 0.30, 0.45]),
    }
    computed = await generate_run(
        row,
        members,
        s0,
        correlation,
        params,
        ["AAA", "BBB", "CCC"],
        default_risk(),
        1,
        SilentProgress(),
        scenario=None,
    )
    assert computed.paths is not None
    for i, summary in enumerate(computed.summaries):
        expected = k6(computed.paths[:, -1, i], float(s0[i]))
        assert (summary.var95, summary.cvar95) == expected
        assert summary.var95 <= summary.cvar95


@pytest.mark.db
async def test_a_stored_run_holds_k6_statistics(run_world: RunWorld) -> None:
    risk = default_risk()
    deps = Dependencies(run_world.source, run_world.correlations, run_world.calibrator, risk)
    worker = Worker(
        run_world.database,
        run_world.queue,
        build_handlers(run_world.settings, run_world.database, deps),
        worker_id="k6-worker",
    )
    basket = await run_world.basket(3)
    queued = await submit(run_world, run_body(basket, n_paths=500, n_steps=40, seed=11))
    assert await worker.run_once()
    done = await poll(run_world, queued["id"])
    assert done["status"] == "completed", done
    run_id = uuid.UUID(done["id"])

    stored = await run_world.sql(
        "SELECT s.var95, s.cvar95, ri.s0 FROM run_statistics s"
        " JOIN run_instrument ri ON ri.run_id = s.run_id AND ri.instrument_id = s.instrument_id"
        " WHERE s.run_id = :r ORDER BY ri.position",
        r=run_id,
    )
    async with run_world.database.transaction() as session:
        paths, _ = await regenerate(session, run_id)  # bit for bit the job's paths (B-FR-14)
    assert len(stored) == 3
    for i, row in enumerate(stored):
        assert (row.var95, row.cvar95) == k6(paths[:, -1, i], float(row.s0))
        assert row.var95 <= row.cvar95
    # the served values are the stored ones
    served: list[dict[str, Any]] = done["statistics"]
    assert [Decimal(s["var95"]) for s in served] == [r.var95 for r in stored]
    assert [Decimal(s["cvar95"]) for s in served] == [r.cvar95 for r in stored]
    [event] = await run_world.events("sim.completed", done["id"])
    assert event["data"]["risk"] == risk.version != "reference-7.6"
