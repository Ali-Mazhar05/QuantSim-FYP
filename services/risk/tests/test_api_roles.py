"""Every route of the risk service has a declared rule (ADR 07 D8, C-FR-15, C-NFR-12): starting an
analysis needs ``run_tda`` (analyst, quant, admin), every read is open to any signed-in role, and
no token or a forged one is refused with 401. The same table as the trading service's test."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from qs_risk.adapters.file_correlations import FileCorrelationSource
from qs_risk.settings import RiskSettings
from qs_template import Database
from qs_template.auth import Role
from tests.support.analyses import analysed
from tests.support.auth import API, bearer, make_token, risk_app
from tests.support.correlations import blank_assets, make_correlation_file

pytestmark = pytest.mark.db

ALL_ROLES = frozenset(Role)
RUN_TDA = frozenset({Role.ANALYST, Role.QUANT, Role.ADMIN})
A = "/tda/analyses/{analysis_id}"
W = A + "/windows/{window_id}"

# (method, path under /api/risk) -> the roles allowed; None for the open health routes
MATRIX: dict[tuple[str, str], frozenset[Role] | None] = {
    ("GET", "/health"): None,
    ("GET", "/ready"): None,
    ("POST", "/tda/analyses"): RUN_TDA,
    ("GET", "/tda/analyses"): ALL_ROLES,
    ("GET", A): ALL_ROLES,
    ("GET", A + "/windows"): ALL_ROLES,
    ("GET", W + "/distance"): ALL_ROLES,
    ("GET", W + "/diagram"): ALL_ROLES,
    ("GET", W + "/betti"): ALL_ROLES,
    ("GET", W + "/landscape"): ALL_ROLES,
    ("GET", W + "/complex"): ALL_ROLES,
    ("GET", A + "/scores"): ALL_ROLES,
    ("GET", A + "/transitions"): ALL_ROLES,
    ("GET", A + "/signal"): ALL_ROLES,
}


@pytest.fixture
async def http(
    migrated_database_url: str, tmp_path: Path
) -> AsyncIterator[tuple[httpx.AsyncClient, str, str]]:
    """The app on a migrated database, one stored analysis and one of its analysed windows."""
    settings = RiskSettings(
        database_url=SecretStr(migrated_database_url),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        auth_jwks_url="http://127.0.0.1:1/jwks.json",
        content_hash="test-hash",
    )
    path = make_correlation_file(tmp_path / "windows.json", 8, 6, seed=5)
    blank_assets(path, 0, ["S01"], "constant_series")  # window 0 is skipped, window 1 is not
    database = Database(settings)
    analysis_id = await analysed(database, settings, path)
    app = risk_app(settings, database, FileCorrelationSource(path))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://risk"
    ) as client:
        windows = await client.get(
            f"{API}/tda/analyses/{analysis_id}/windows", headers=bearer(make_token(Role.VIEWER))
        )
        window_id = next(w["id"] for w in windows.json()["items"] if w["skipped_reason"] is None)
        yield client, str(analysis_id), window_id
    await database.close()


async def test_every_route_has_the_expected_status_per_role(
    http: tuple[httpx.AsyncClient, str, str],
) -> None:
    client, analysis_id, window_id = http
    # Every route of the service is in the table, and nothing else
    document = (await client.get(f"{API}/openapi.json")).json()
    found = {
        (method.upper(), path.removeprefix(API))
        for path, operations in document["paths"].items()
        for method in operations
    }
    assert found == set(MATRIX)

    callers = [
        ("no token", {}),
        ("forged", bearer(make_token(Role.ADMIN, forged=True))),
        *((role.value, bearer(make_token(role))) for role in Role),
    ]
    for (method, path), allowed in MATRIX.items():
        if allowed is None:
            continue
        url = API + path.format(analysis_id=analysis_id, window_id=window_id)
        if path.endswith("/complex"):
            url += "?scale=1.0"
        for who, headers in callers:
            body = None
            if method == "POST":
                body = {
                    "instrument_ids": [str(uuid.uuid4()) for _ in range(8)],
                    "start": "2015-01-02",
                    "end": "2026-06-30",
                }
                headers = headers | {"Idempotency-Key": uuid.uuid4().hex}
            response = await client.request(method, url, headers=headers, json=body)
            where = (method, path, who, response.text[:200])
            if who in ("no token", "forged"):
                assert response.status_code == 401, where
            elif Role(who) in allowed:
                assert response.status_code == (202 if method == "POST" else 200), where
            else:
                assert response.status_code == 403, where
                assert response.json()["status"] == 403, where
