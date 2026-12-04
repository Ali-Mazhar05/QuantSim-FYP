"""Signed tokens for every role, and the risk app wired with the matching public key, for tests
that call the HTTP API. The same approach as the simulation and market tests."""

import json
import time
import uuid
from typing import Any, cast

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from jwt.algorithms import RSAAlgorithm

from qs_risk.main import build_app
from qs_risk.ports import CorrelationSource
from qs_risk.settings import RiskSettings
from qs_template import Database
from qs_template.auth import Authenticator, Role, StaticKeys
from qs_template.revocation import RevocationList

API = "/api/risk"
KEY_ID = "test-key-1"
_PRIVATE = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_FORGED = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks() -> dict[str, Any]:
    public: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(_PRIVATE.public_key()))
    public.update({"kid": KEY_ID, "alg": "RS256", "use": "sig"})
    return {"keys": [public]}


def make_token(role: Role, *, user_id: uuid.UUID | None = None, forged: bool = False) -> str:
    """A platform-shaped token for ``role``; ``forged`` signs it with a key the service does not
    trust."""
    now = int(time.time())
    claims = {
        "sub": str(user_id or uuid.uuid4()),
        "username": f"{role.value}.user",
        "role": role.value,
        "jti": uuid.uuid4().hex,
        "iat": now,
        "exp": now + 600,
        "iss": "quantsim-platform",
        "aud": "quantsim",
    }
    key = _FORGED if forged else _PRIVATE
    return jwt.encode(claims, key, algorithm="RS256", headers={"kid": KEY_ID})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


class NoRevocations:
    """A Redis with nothing in it: no token is revoked."""

    async def get(self, key: str) -> None:
        return None

    async def set(self, *args: Any, **kwargs: Any) -> None:
        return None

    async def ping(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None


def risk_app(
    settings: RiskSettings, database: Database, source: CorrelationSource | None
) -> FastAPI:
    return build_app(
        settings,
        database=database,
        revocations=RevocationList(cast(Any, NoRevocations())),
        authenticator=Authenticator(settings, jwks=StaticKeys(_jwks())),
        source=source,
    )
