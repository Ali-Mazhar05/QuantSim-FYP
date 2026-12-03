"""POST /api/risk/tda/analyses (ADR 07 D1, D8; C-FR-11, C-NFR-10, C-NFR-11): the basket and the
dates are checked, a viewer cannot start, the Idempotency-Key is required and returns the first
answer, and a deployment without a correlation source says so."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text

from qs_risk.adapters.file_correlations import FileCorrelationSource
from qs_risk.ports import CorrelationSource
from qs_risk.settings import RiskSettings
from qs_template import Database
from qs_template.auth import Role
from tests.support.auth import API, bearer, make_token, risk_app
from tests.support.correlations import make_correlation_file

pytestmark = pytest.mark.db

ANALYSES = f"{API}/tda/analyses"
INVALID = "urn:quantsim:problem:invalid-tda-request"


def body(size: int = 8, **override: Any) -> dict[str, Any]:
    return {
        "instrument_ids": [str(uuid.uuid4()) for _ in range(size)],
        "start": "2015-01-02",
        "end": "2026-06-30",
        "window_length": 60,
        "step": 5,
    } | override


def key() -> dict[str, str]:
    return {"Idempotency-Key": uuid.uuid4().hex}


class Api:
    def __init__(self, http: httpx.AsyncClient, database: Database) -> None:
        self.http = http
        self.database = database

    async def post(
        self, role: Role, payload: Any, headers: dict[str, str], **kw: Any
    ) -> httpx.Response:
        token = make_token(role, **kw)
        return await self.http.post(ANALYSES, json=payload, headers=bearer(token) | headers)

    async def count(self, query: str, **params: Any) -> int:
        async with self.database.transaction() as session:
            return int((await session.execute(text(query), params)).scalar_one())


async def client_for(url: str, source: CorrelationSource | None) -> AsyncIterator[Api]:
    settings = RiskSettings(
        database_url=SecretStr(url),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        auth_jwks_url="http://127.0.0.1:1/jwks.json",
        content_hash="test-hash",
    )
    database = Database(settings)
    app = risk_app(settings, database, source)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://risk"
    ) as http:
        yield Api(http, database)
    await database.close()


@pytest.fixture
async def api(migrated_database_url: str, tmp_path: Path) -> AsyncIterator[Api]:
    path = make_correlation_file(tmp_path / "windows.json", 8, 20, seed=3)
    async for client in client_for(migrated_database_url, FileCorrelationSource(path)):
        yield client


def assert_invalid(response: httpx.Response, words: str) -> None:
    assert response.status_code == 422, response.text
    problem = response.json()
    assert problem["type"] == INVALID
    assert words in problem["detail"]


async def test_a_basket_of_7_is_refused_with_422(api: Api) -> None:
    response = await api.post(Role.ANALYST, body(7), key())
    assert_invalid(response, "at least 8")


async def test_a_basket_of_41_is_refused_with_422(api: Api) -> None:
    response = await api.post(Role.ANALYST, body(41), key())
    assert_invalid(response, "at most 40")


@pytest.mark.parametrize(
    ("payload", "words"),
    [
        (body(start="2020-01-01", end="2020-01-01"), "start must be before end"),
        (body(start="2021-01-01", end="2020-01-01"), "start must be before end"),
        (body(window_length=19), "window_length"),
        (body(step=0), "step"),
    ],
)
async def test_bad_dates_and_schedules_are_refused_with_422(
    api: Api, payload: dict[str, Any], words: str
) -> None:
    assert_invalid(await api.post(Role.ANALYST, payload, key()), words)


async def test_a_repeated_instrument_is_refused_with_422(api: Api) -> None:
    payload = body(8)
    payload["instrument_ids"][7] = payload["instrument_ids"][0]
    assert_invalid(await api.post(Role.ANALYST, payload, key()), "once")


async def test_a_missing_idempotency_key_is_refused_with_422(api: Api) -> None:
    response = await api.post(Role.ANALYST, body(), {})
    assert response.status_code == 422, response.text
    assert "Idempotency-Key" in response.text


async def test_the_same_idempotency_key_returns_the_first_answer(api: Api) -> None:
    user = uuid.uuid4()
    headers = key()
    first = await api.post(Role.QUANT, body(), headers, user_id=user)
    again = await api.post(Role.QUANT, body(10), headers, user_id=user)  # even with another body

    assert first.status_code == again.status_code == 202
    assert first.json() == again.json()
    accepted = first.json()
    assert await api.count("SELECT count(*) FROM tda_analysis WHERE owner_id = :u", u=user) == 1
    assert (
        await api.count(
            "SELECT count(*) FROM job WHERE idempotency_key = :k",
            k=f"tda:{user}:{headers['Idempotency-Key']}",
        )
        == 1
    )
    assert (
        await api.count(
            "SELECT count(*) FROM tda_analysis WHERE id = :a AND job_id = :j AND status = 'queued'",
            a=accepted["id"],
            j=accepted["job_id"],
        )
        == 1
    )
    # another user's same key is their own request
    other = await api.post(Role.QUANT, body(), headers)
    assert other.status_code == 202 and other.json()["id"] != accepted["id"]


async def test_an_analyst_starts_an_analysis_and_its_job(api: Api) -> None:
    response = await api.post(Role.ANALYST, body(40), key())
    assert response.status_code == 202, response.text
    accepted = response.json()
    assert (
        await api.count(
            "SELECT count(*) FROM job WHERE id = :j AND kind = 'tda.analysis'"
            " AND payload->>'analysis_id' = :a",
            j=accepted["job_id"],
            a=accepted["id"],
        )
        == 1
    )


async def test_a_viewer_cannot_start(api: Api) -> None:
    response = await api.post(Role.VIEWER, body(), key())
    assert response.status_code == 403


async def test_no_token_is_refused_with_401(api: Api) -> None:
    response = await api.http.post(ANALYSES, json=body(), headers=key())
    assert response.status_code == 401


async def test_no_correlation_source_answers_503(migrated_database_url: str) -> None:
    async for client in client_for(migrated_database_url, None):
        response = await client.post(Role.ANALYST, body(), key())
        assert response.status_code == 503
        assert response.json()["type"] == "urn:quantsim:problem:tda-unavailable"
