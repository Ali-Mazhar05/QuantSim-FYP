"""What a run may ask for (``GET /api/simulation/limits``): the page checks a run before sending it,
so the numbers must be the service's own and the cap must be this deployment's."""

import httpx
import pytest

from qs_simulation.domain.runs import MAX_INSTRUMENTS, MIN_PATHS
from qs_simulation.main import build_app
from qs_simulation.models import MAX_PATHS, MAX_STEPS
from qs_simulation.settings import SimulationSettings
from qs_template import Database
from qs_template.auth import Authenticator, Role, StaticKeys
from qs_template.revocation import RevocationList
from tests.auth_support import API, _jwks, bearer, make_token

URL = f"{API}/limits"


def client_for(settings: SimulationSettings) -> httpx.AsyncClient:
    from fakeredis import FakeAsyncRedis

    app = build_app(
        settings,
        database=Database(settings),
        revocations=RevocationList(FakeAsyncRedis()),
        authenticator=Authenticator(settings, jwks=StaticKeys(_jwks())),
    )
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://simulation")


@pytest.mark.parametrize("cap", [20_000_000, 60_000_000])
async def test_the_limits_are_the_services_own_and_the_cap_is_this_deployments(
    settings: SimulationSettings, cap: int
) -> None:
    async with client_for(settings.model_copy(update={"max_run_values": cap})) as http:
        response = await http.get(URL, headers=bearer(make_token(Role.VIEWER)))
    assert response.status_code == 200, response.text
    assert response.json() == {
        "min_paths": MIN_PATHS,
        "max_paths": MAX_PATHS,
        "max_steps": MAX_STEPS,
        "max_instruments": MAX_INSTRUMENTS,
        "max_run_values": cap,
        "full_storage_max_values": 252_000,
        "full_storage_max_instruments": 10,
    }


async def test_every_signed_in_role_reads_the_limits_and_others_are_refused(
    settings: SimulationSettings,
) -> None:
    async with client_for(settings) as http:
        for role in Role:
            assert (await http.get(URL, headers=bearer(make_token(role)))).status_code == 200, role
        assert (await http.get(URL)).status_code == 401
        forged = bearer(make_token(Role.ADMIN, forged=True))
        assert (await http.get(URL, headers=forged)).status_code == 401
