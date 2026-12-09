"""B-NFR-11 (NFR-SEC-001): every route of the simulation service answers exactly the roles declared
for it. The matrix must name every route in the OpenAPI, so a new route cannot ship without a rule;
then every route is called by an anonymous caller, a forged token, each role and a platform-issued
service token (ADR 09: read-only, like a viewer), on real data, through the real app and database.
The same approach as ``services/market/tests/test_instruments_api.py``."""

import time
import uuid
from typing import Any

import jwt
import pytest
from fakeredis import FakeAsyncRedis

from qs_simulation.main import build_app
from qs_simulation.settings import SimulationSettings
from qs_template.auth import ROLE_CAPABILITIES, Capability, Role
from qs_template.revocation import RevocationList
from tests.auth_support import _PRIVATE, API, KEY_ID, bearer, make_token
from tests.run_support import RunWorld, run_body
from tests.test_runs import complete

EVERYONE = "everyone"  # no token needed
SERVICE = "service"  # a platform-issued service token
READERS = frozenset({Role.ADMIN, Role.QUANT, Role.ANALYST, Role.VIEWER, SERVICE})
QUANTS = frozenset({Role.ADMIN, Role.QUANT})  # calibrate_models, launch_simulations
ADMIN_ONLY = frozenset({Role.ADMIN})  # configure_system

# (method, path) -> who may call it (the plan's endpoint table: "write quant", reads "all")
MATRIX: dict[tuple[str, str], str | frozenset[Role | str]] = {
    ("GET", "/health"): EVERYONE,
    ("GET", "/ready"): EVERYONE,
    ("POST", "/calibrations"): QUANTS,
    ("GET", "/calibrations"): READERS,
    ("GET", "/calibrations/{calibration_id}"): READERS,
    ("GET", "/admin/queue"): ADMIN_ONLY,
    ("GET", "/limits"): READERS,
    ("GET", "/scenarios"): READERS,
    ("POST", "/scenarios"): QUANTS,
    ("POST", "/runs"): QUANTS,
    ("GET", "/runs"): READERS,
    ("POST", "/runs/{run_id}/scenarios"): QUANTS,
    ("GET", "/runs/{run_id}"): READERS,
    ("GET", "/runs/{run_id}/paths"): READERS,
    ("GET", "/runs/{run_id}/quantiles"): READERS,
    ("GET", "/runs/{run_id}/ticks"): READERS,
}

# what a caller who is allowed gets, where it is not 200
ALLOWED_STATUS: dict[tuple[str, str], tuple[int, ...]] = {
    ("GET", "/ready"): (200, 503),
    ("POST", "/calibrations"): (202,),
    ("POST", "/scenarios"): (201,),
    ("POST", "/runs"): (202,),
    ("POST", "/runs/{run_id}/scenarios"): (202,),
}


def test_every_route_has_a_declared_rule(settings: SimulationSettings) -> None:
    app = build_app(settings, revocations=RevocationList(FakeAsyncRedis()))
    found = {
        (method.upper(), path.removeprefix(API))
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }
    assert found == set(MATRIX)
    assert set(ALLOWED_STATUS) <= set(MATRIX)


def service_token(name: str = "trading") -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "quantsim-platform",
        "aud": "quantsim",
        "sub": f"service:{name}",
        "kind": "service",
        "role": "viewer",
        "jti": uuid.uuid4().hex,
        "iat": now,
        "iat_ms": now * 1000,
        "exp": now + 600,
    }
    return jwt.encode(claims, _PRIVATE, algorithm="RS256", headers={"kid": KEY_ID})


def body_for(
    method: str, path: str, n: int, instrument_id: str, basket: list[tuple[uuid.UUID, uuid.UUID]]
) -> dict[str, Any] | None:
    if method != "POST":
        return None
    if path == "/calibrations":
        return {
            "instrument_id": instrument_id,
            "model": "gbm",
            "window_start": "2019-01-02",
            "window_end": "2020-12-31",
        }
    if path == "/scenarios":
        return {
            "code": f"matrix_{n}",
            "name": f"Matrix {n}",
            "type": "price_shock",
            "params": {"drop": 0.1, "at_step": 2},
        }
    if path == "/runs":
        return run_body(basket, n_paths=20, n_steps=1, seed=n)
    if path == "/runs/{run_id}/scenarios":
        return {"scenario": "matrix_crash"}
    raise AssertionError(f"no body for {method} {path}")


@pytest.mark.db
async def test_every_route_allows_exactly_the_declared_roles(run_world: RunWorld) -> None:
    admin = bearer(make_token(Role.ADMIN))
    basket = await run_world.basket(1)
    instrument_id = str(basket[0][0])
    done = await complete(run_world, run_body(basket, n_paths=20, n_steps=3))
    assert done["status"] == "completed", done
    crash = {
        "code": "matrix_crash",
        "name": "Matrix crash",
        "type": "price_shock",
        "params": {"drop": 0.2, "at_step": 2},
    }
    made = await run_world.client.post(f"{API}/scenarios", json=crash, headers=admin)
    assert made.status_code == 201, made.text
    queued = await run_world.client.post(
        f"{API}/calibrations",
        json=body_for("POST", "/calibrations", 0, instrument_id, basket),
        headers=admin,
    )
    assert queued.status_code == 202, queued.text
    calibration_id = queued.json()["id"]

    callers: list[tuple[str, dict[str, str]]] = [
        ("anonymous", {}),
        ("forged", bearer(make_token(Role.ADMIN, forged=True))),
        (SERVICE, bearer(service_token())),
    ] + [(role.value, bearer(make_token(role))) for role in Role]
    n = 0
    for (method, path), rule in MATRIX.items():
        url = API + path.replace("{run_id}", done["id"]).replace("{calibration_id}", calibration_id)
        params: dict[str, Any] | None = {"path": 0} if path.endswith("/ticks") else None
        if path.endswith("/paths"):
            params = {"instrument": instrument_id, "count": 1}
        for who, headers in callers:
            n += 1
            response = await run_world.client.request(
                method,
                url,
                headers=headers,
                params=params,
                json=body_for(method, path, n, instrument_id, basket),
            )
            where = (method, path, who, response.status_code, response.text[:300])
            if rule == EVERYONE:
                assert response.status_code in ALLOWED_STATUS.get((method, path), (200,)), where
                continue
            assert isinstance(rule, frozenset)
            if who in {str(r) for r in rule}:
                assert response.status_code in ALLOWED_STATUS.get((method, path), (200,)), where
            elif who in ("anonymous", "forged"):
                assert response.status_code == 401, where
            else:
                assert response.status_code == 403, where


def test_the_matrix_rules_follow_the_role_capabilities() -> None:
    """The writers are exactly the roles holding the capability each route checks."""

    def holders(capability: Capability) -> frozenset[Role | str]:
        return frozenset(r for r, caps in ROLE_CAPABILITIES.items() if capability in caps)

    assert holders(Capability.CALIBRATE_MODELS) == QUANTS
    assert holders(Capability.LAUNCH_SIMULATIONS) == QUANTS
    assert holders(Capability.CONFIGURE_SYSTEM) == ADMIN_ONLY
