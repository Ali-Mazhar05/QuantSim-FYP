"""Ensemble backtests against a real trading_db, wired as deployed (A20, I2-48): a submit
creates the ensemble and its job, the worker runs every path over the synthetic fixture,
the summary matches the stored outcomes, a retried job runs only the missing paths, the
same request returns the same ensemble, and a replay portfolio is refused."""

import dataclasses
import shutil
import sys
import uuid
from collections.abc import Awaitable, Callable, Iterator
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from api_support import API, MOMENTUM, as_role, client_for, db_app, make_settings, portfolio_body
from sqlalchemy import func, select

from qs_template import Database
from qs_template.auth import Role
from qs_template.jobs import Worker
from qs_trading.adapters.file_environment import FileEnvironment, file_environments
from qs_trading.engine.store import load_spec
from qs_trading.ensemble import path_spec, run_path, summarise
from qs_trading.ensemble_store import store_path
from qs_trading.jobs import ENGINE_ENSEMBLE, build_handlers, job_queue
from qs_trading.models import ensemble, ensemble_path, job, trade_event

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "db"))
from trading_db_support import TradingDb, migrated_database, run

pytestmark = pytest.mark.db

SYNTHETIC = Path(__file__).resolve().parents[1] / "fixtures/contracts/synthetic_ticks.json"
RUN_ID = "91fc2771-788d-5a18-99f9-b724c10ea8c8"
PATHS = 3

Scenario = Callable[[httpx.AsyncClient, Database, Path], Awaitable[None]]


@pytest.fixture(scope="module")
def trading_db() -> Iterator[TradingDb]:
    with migrated_database() as database:
        yield database


def serve(trading_db: TradingDb, tmp_path: Path, scenario: Scenario) -> None:
    async def main() -> None:
        settings = make_settings(trading_db.app_url)
        database = Database(settings)
        shutil.copy(SYNTHETIC, tmp_path / f"{RUN_ID}.json")
        try:
            async with client_for(db_app(database, settings)) as http:
                await scenario(http, database, tmp_path)
        finally:
            await database.close()

    run(main())


async def _portfolio(http: httpx.AsyncClient, *, simulation: bool = True) -> str:
    quant = as_role(Role.QUANT)
    strategy = await http.post(f"{API}/strategies", json=MOMENTUM, headers=quant)
    assert strategy.status_code == 201, strategy.text
    overrides = (
        {"replay_environment_id": None, "simulation_run_id": RUN_ID, "path_index": 0}
        if simulation
        else {}
    )
    body = portfolio_body(
        strategy.json()["id"], slippage_model={"kind": "fixed_bps", "bps": "5"}, **overrides
    )
    created = await http.post(f"{API}/portfolios", json=body, headers=quant)
    assert created.status_code == 201, created.text
    portfolio_id: str = created.json()["id"]
    return portfolio_id


async def _drain(database: Database, tmp_path: Path) -> None:
    queue = job_queue(make_settings())
    handlers = build_handlers(database, file_environments(tmp_path), queue)
    worker = Worker(database, queue, {ENGINE_ENSEMBLE: handlers[ENGINE_ENSEMBLE]})
    while await worker.run_once():
        pass


def test_an_ensemble_runs_every_path_and_stores_its_distribution(
    trading_db: TradingDb, tmp_path: Path
) -> None:
    async def scenario(http: httpx.AsyncClient, database: Database, tmp_path: Path) -> None:
        portfolio_id = await _portfolio(http)
        url = f"{API}/portfolios/{portfolio_id}/ensembles"
        accepted = await http.post(url, json={"paths": PATHS}, headers=as_role(Role.QUANT))
        assert accepted.status_code == 202, accepted.text
        ensemble_id = accepted.json()["ensemble_id"]

        await _drain(database, tmp_path)

        detail = (await http.get(f"{url}/{ensemble_id}", headers=as_role(Role.VIEWER))).json()
        assert detail["status"] == "succeeded", detail
        assert detail["progress"] == 1.0
        assert [o["path_index"] for o in detail["outcomes"]] == [0, 1, 2]
        assert detail["completed_at"] is not None
        assert detail["var_95"] is None  # three paths: below K6's 20 returns

        # The stored outcomes are exactly the in-memory runs of each path
        async with database.transaction() as session:
            spec = await load_spec(session, uuid.UUID(portfolio_id))
        expected = [
            await run_path(path_spec(spec, i), FileEnvironment(SYNTHETIC, path_index=i))
            for i in range(PATHS)
        ]
        assert [o["final_hash"] for o in detail["outcomes"]] == [o.final_hash for o in expected]
        summary = summarise(expected, Decimal(detail["initial_capital"]))
        assert detail["distribution_hash"] == summary.distribution_hash
        assert Decimal(detail["p_loss"]) == summary.p_loss
        assert Decimal(detail["mean_return"]) == summary.mean_return
        assert sum(b["count"] for b in detail["histogram"]) == PATHS

        # The ensemble never writes the portfolio's own trade log
        async with database.transaction() as session:
            logged = await session.scalar(
                select(func.count())
                .select_from(trade_event)
                .where(trade_event.c.portfolio_id == uuid.UUID(portfolio_id))
            )
        assert logged == 0

        # Asking again returns the same ensemble, which has already run
        again = await http.post(url, json={"paths": PATHS}, headers=as_role(Role.QUANT))
        assert again.json() == {**accepted.json(), "status": "succeeded", "created": False}

    serve(trading_db, tmp_path, scenario)


def test_a_retried_ensemble_runs_only_the_missing_paths(
    trading_db: TradingDb, tmp_path: Path
) -> None:
    async def scenario(http: httpx.AsyncClient, database: Database, tmp_path: Path) -> None:
        portfolio_id = await _portfolio(http)
        url = f"{API}/portfolios/{portfolio_id}/ensembles"
        accepted = await http.post(url, json={"paths": PATHS}, headers=as_role(Role.QUANT))
        ensemble_id = uuid.UUID(accepted.json()["ensemble_id"])

        # A worker that died after path 1: its row is kept, with a marker in the hash
        async with database.transaction() as session:
            spec = await load_spec(session, uuid.UUID(portfolio_id))
        done = await run_path(path_spec(spec, 1), FileEnvironment(SYNTHETIC, path_index=1))
        marked = dataclasses.replace(done, final_hash="kept-from-the-first-worker")
        async with database.transaction() as session:
            await store_path(session, ensemble_id, marked)

        await _drain(database, tmp_path)

        async with database.transaction() as session:
            rows = list(
                await session.execute(
                    select(ensemble_path.c.path_index, ensemble_path.c.final_hash)
                    .where(ensemble_path.c.ensemble_id == ensemble_id)
                    .order_by(ensemble_path.c.path_index)
                )
            )
            completed = await session.scalar(
                select(ensemble.c.completed_at).where(ensemble.c.id == ensemble_id)
            )
        assert [r.path_index for r in rows] == [0, 1, 2]
        assert rows[1].final_hash == "kept-from-the-first-worker"
        assert completed is not None

    serve(trading_db, tmp_path, scenario)


def test_a_replay_portfolio_is_refused_and_queues_nothing(
    trading_db: TradingDb, tmp_path: Path
) -> None:
    async def scenario(http: httpx.AsyncClient, database: Database, tmp_path: Path) -> None:
        portfolio_id = await _portfolio(http, simulation=False)
        response = await http.post(
            f"{API}/portfolios/{portfolio_id}/ensembles",
            json={"paths": 2},
            headers=as_role(Role.QUANT),
        )
        assert response.status_code == 409, response.text
        assert response.json()["type"] == "urn:quantsim:problem:not-a-simulation"
        async with database.transaction() as session:
            queued = await session.scalar(
                select(func.count()).select_from(job).where(job.c.kind == ENGINE_ENSEMBLE)
            )
            made = await session.scalar(
                select(func.count())
                .select_from(ensemble)
                .where(ensemble.c.portfolio_id == uuid.UUID(portfolio_id))
            )
        assert made == 0
        # The other tests of this module queued exactly one ensemble job each
        assert queued == 2

    serve(trading_db, tmp_path, scenario)
