"""Ensemble routes over the in-memory store (A20, I2-48): submit, repeat, refuse a replay
portfolio, and serve the outcomes with their histogram."""

import uuid
from decimal import Decimal

import httpx
from api_support import API, MOMENTUM, FakeStore, as_role, client_for, fake_app, portfolio_body

from qs_template.auth import Role
from qs_trading.ensemble import PathOutcome, summarise

RUN_ID = "91fc2771-788d-5a18-99f9-b724c10ea8c8"


async def _portfolio(http: httpx.AsyncClient, *, simulation: bool = True) -> str:
    quant = as_role(Role.QUANT)
    strategy = await http.post(f"{API}/strategies", json=MOMENTUM, headers=quant)
    body = (
        portfolio_body(
            strategy.json()["id"],
            name="Simulation portfolio",
            replay_environment_id=None,
            simulation_run_id=RUN_ID,
            path_index=0,
        )
        if simulation
        else portfolio_body(strategy.json()["id"])
    )
    created = await http.post(f"{API}/portfolios", json=body, headers=quant)
    assert created.status_code == 201, created.text
    portfolio_id: str = created.json()["id"]
    return portfolio_id


async def test_a_submit_is_202_and_the_same_path_count_returns_the_same_ensemble() -> None:
    store = FakeStore()
    async with client_for(fake_app(store)) as http:
        portfolio_id = await _portfolio(http)
        url = f"{API}/portfolios/{portfolio_id}/ensembles"
        quant = as_role(Role.QUANT)

        first = await http.post(url, json={"paths": 50}, headers=quant)
        assert first.status_code == 202, first.text
        accepted = first.json()
        assert accepted["created"] is True and accepted["status"] == "queued"
        assert first.headers["location"] == f"{url}/{accepted['ensemble_id']}"

        again = await http.post(url, json={"paths": 50}, headers=quant)
        assert again.status_code == 202
        assert again.json()["ensemble_id"] == accepted["ensemble_id"]
        assert again.json()["created"] is False

        keyed = await http.post(url, json={"paths": 50}, headers={**quant, "Idempotency-Key": "k"})
        assert keyed.json()["ensemble_id"] != accepted["ensemble_id"]
        other = await http.post(url, json={"paths": 10}, headers=quant)
        assert other.json()["ensemble_id"] != accepted["ensemble_id"]

        listed = await http.get(url, headers=as_role(Role.VIEWER))
        assert listed.status_code == 200
        assert [e["paths"] for e in listed.json()] == [10, 50, 50]
        assert listed.json()[0]["simulation_run_id"] == RUN_ID


async def test_a_replay_portfolio_is_refused_with_not_a_simulation() -> None:
    async with client_for(fake_app(FakeStore())) as http:
        portfolio_id = await _portfolio(http, simulation=False)
        response = await http.post(
            f"{API}/portfolios/{portfolio_id}/ensembles",
            json={"paths": 5},
            headers=as_role(Role.QUANT),
        )
        assert response.status_code == 409, response.text
        assert response.json()["type"] == "urn:quantsim:problem:not-a-simulation"


async def test_paths_must_be_between_1_and_100() -> None:
    async with client_for(fake_app(FakeStore())) as http:
        portfolio_id = await _portfolio(http)
        url = f"{API}/portfolios/{portfolio_id}/ensembles"
        for paths in (0, 101, "3.5"):
            response = await http.post(url, json={"paths": paths}, headers=as_role(Role.QUANT))
            assert response.status_code == 422, (paths, response.text)
        unknown = await http.post(
            f"{API}/portfolios/{uuid.uuid4()}/ensembles",
            json={"paths": 3},
            headers=as_role(Role.QUANT),
        )
        assert unknown.status_code == 404


async def test_the_detail_serves_outcomes_statistics_and_histogram() -> None:
    store = FakeStore()
    async with client_for(fake_app(store)) as http:
        portfolio_id = await _portfolio(http)
        url = f"{API}/portfolios/{portfolio_id}/ensembles"
        accepted = (await http.post(url, json={"paths": 4}, headers=as_role(Role.QUANT))).json()
        ensemble_id = uuid.UUID(accepted["ensemble_id"])

        outcomes = [
            PathOutcome(i, "xxh3:1", 60, Decimal(v), Decimal(r), f"h{i}")
            for i, (v, r) in enumerate(
                [("11000.00", "0.1"), ("9500.00", "-0.05"), ("10000.00", "0"), ("7500.00", "-0.25")]
            )
        ]
        summary = summarise(outcomes, Decimal("10000"))
        key = next(iter(store.ensembles))
        store.ensembles[key] = store.ensembles[key].model_copy(
            update={
                "status": "succeeded",
                "progress": 1.0,
                "p_loss": format(summary.p_loss, "f"),
                "distribution_hash": summary.distribution_hash,
            }
        )
        store.ensemble_paths[ensemble_id] = outcomes

        detail = await http.get(f"{url}/{ensemble_id}?bins=5", headers=as_role(Role.ANALYST))
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["status"] == "succeeded" and body["p_loss"] == "0.500000000000"
        assert [o["path_index"] for o in body["outcomes"]] == [0, 1, 2, 3]
        assert body["outcomes"][3]["final_value"] == "7500.00"
        assert len(body["histogram"]) == 5
        assert sum(b["count"] for b in body["histogram"]) == 4
        assert body["histogram"][0]["lower"] == "-0.250000000000"
        assert body["histogram"][-1]["upper"] == "0.100000000000"
        assert body["distribution_hash"] == summary.distribution_hash

        too_many = await http.get(f"{url}/{ensemble_id}?bins=51", headers=as_role(Role.ANALYST))
        assert too_many.status_code == 422
        missing = await http.get(f"{url}/{uuid.uuid4()}", headers=as_role(Role.ANALYST))
        assert missing.status_code == 404
