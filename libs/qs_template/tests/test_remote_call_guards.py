"""A-NFR-09 fault injection: the kit's own remote calls, the service-token fetch and the
JWKS fetch, have a timeout, a retry budget and a circuit breaker, like every
:class:`~qs_template.service_client.ServiceClient` call. Transient failures (503, a
timeout) are retried and then succeed; a provider that stays down opens the breaker, after
which calls fail fast without being sent; a 4xx is never retried."""

import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from pydantic import SecretStr

from qs_template.auth import JwksCache
from qs_template.errors import ServiceError
from qs_template.service_client import (
    CircuitBreaker,
    ClientCredentialsToken,
    RetryBudget,
    ServiceCallError,
)

TOKEN_URL = "http://platform:8000/api/platform/service-tokens"
JWKS_URL = "http://platform:8000/.well-known/jwks.json"
SECRET = SecretStr("s" * 40)
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks() -> dict[str, Any]:
    entry: dict[str, Any] = json.loads(RSAAlgorithm.to_jwk(KEY.public_key()))
    entry.update({"kid": "key-1", "alg": "RS256", "use": "sig"})
    return {"keys": [entry]}


class Provider:
    """Answers each request with the next scripted outcome (the last one repeats): a
    status code, or ``"timeout"`` for a request that times out. Counts requests."""

    def __init__(self, *outcomes: int | str, body: dict[str, Any] | None = None) -> None:
        self.outcomes: Iterator[int | str] = iter(outcomes)
        self.last: int | str = outcomes[0]
        self.body = body or {"access_token": "token-1", "expires_in": 600}
        self.requests = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        self.last = next(self.outcomes, self.last)
        if self.last == "timeout":
            raise httpx.ReadTimeout("timed out", request=request)
        status = int(self.last)
        return httpx.Response(status, json=self.body if status == 200 else {})


class Sleeps:
    """Records backoff waits instead of waiting."""

    def __init__(self) -> None:
        self.waits: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.waits.append(seconds)


def _tokens(
    provider: Provider, sleeps: Sleeps, *, breaker: CircuitBreaker | None = None
) -> ClientCredentialsToken:
    return ClientCredentialsToken(
        TOKEN_URL,
        client_id="trading",
        client_secret=SECRET,
        transport=httpx.MockTransport(provider.handler),
        budget=RetryBudget(retries=2, backoff_seconds=0.1, max_backoff_seconds=1),
        breaker=breaker,
        sleep=sleeps,
    )


def _jwks_cache(
    provider: Provider, sleeps: Sleeps, *, breaker: CircuitBreaker | None = None
) -> JwksCache:
    client = httpx.AsyncClient(transport=httpx.MockTransport(provider.handler))
    return JwksCache(
        JWKS_URL,
        client=client,
        min_refresh_seconds=-1,  # refresh on every unknown kid
        budget=RetryBudget(retries=2, backoff_seconds=0.1, max_backoff_seconds=1),
        breaker=breaker,
        sleep=sleeps,
    )


async def test_the_default_clients_have_a_timeout_budget_and_breaker() -> None:
    tokens = ClientCredentialsToken(TOKEN_URL, client_id="trading", client_secret=SECRET)
    keys = JwksCache(JWKS_URL)
    for client in (tokens._client, keys._client):
        assert client.timeout.read is not None and client.timeout.read <= 5
    assert tokens._budget.retries >= 1 and keys._budget.retries >= 1
    assert tokens.breaker.state == keys.breaker.state == "closed"
    await tokens.close()
    await keys.close()


# --- service-token fetch -----------------------------------------------------------------


@pytest.mark.parametrize("transient", [503, 502, 429, "timeout"])
async def test_a_transient_token_failure_is_retried_then_succeeds(transient: int | str) -> None:
    provider, sleeps = Provider(transient, transient, 200), Sleeps()
    tokens = _tokens(provider, sleeps)

    assert await tokens.token() == "token-1"

    assert provider.requests == 3
    assert len(sleeps.waits) == 2
    assert all(0 <= wait <= 1 for wait in sleeps.waits)
    assert tokens.breaker.state == "closed"
    await tokens.close()


async def test_the_token_retry_budget_is_bounded() -> None:
    provider, sleeps = Provider(503), Sleeps()
    tokens = _tokens(provider, sleeps)

    with pytest.raises(ServiceCallError) as caught:
        await tokens.token()

    assert provider.requests == 3  # one try and two retries, no more
    assert caught.value.status == 503
    assert caught.value.type == "urn:quantsim:problem:service-token-unavailable"
    await tokens.close()


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_a_token_4xx_is_not_retried_and_does_not_trip_the_breaker(status: int) -> None:
    provider, sleeps = Provider(status), Sleeps()
    tokens = _tokens(provider, sleeps)

    with pytest.raises(ServiceCallError) as caught:
        await tokens.token()

    assert provider.requests == 1
    assert sleeps.waits == []
    assert caught.value.status == 503
    assert f"HTTP {status}" in str(caught.value.detail)
    assert tokens.breaker.state == "closed"
    await tokens.close()


async def test_a_token_provider_that_stays_down_opens_the_breaker_and_fails_fast() -> None:
    provider, sleeps = Provider("timeout"), Sleeps()
    breaker = CircuitBreaker(failure_threshold=3, reset_after_seconds=60)
    tokens = _tokens(provider, sleeps, breaker=breaker)

    with pytest.raises(ServiceCallError):
        await tokens.token()
    assert breaker.state == "open"
    sent = provider.requests

    with pytest.raises(ServiceCallError) as caught:
        await tokens.token()

    assert provider.requests == sent  # refused without a request
    assert "not sent" in str(caught.value.detail)
    assert caught.value.type == "urn:quantsim:problem:service-token-unavailable"
    await tokens.close()


async def test_the_token_breaker_lets_a_trial_through_and_closes_on_success() -> None:
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=1, reset_after_seconds=30, clock=lambda: now[0])
    provider, sleeps = Provider(503, 200), Sleeps()
    tokens = _tokens(provider, sleeps, breaker=breaker)
    with pytest.raises(ServiceCallError):
        await tokens.token()
    assert breaker.state == "open"

    now[0] += 31
    assert await tokens.token() == "token-1"
    assert breaker.state == "closed"
    await tokens.close()


# --- JWKS fetch ---------------------------------------------------------------------------


@pytest.mark.parametrize("transient", [503, 504, "timeout"])
async def test_a_transient_jwks_failure_is_retried_then_succeeds(transient: int | str) -> None:
    provider, sleeps = Provider(transient, 200, body=_jwks()), Sleeps()
    keys = _jwks_cache(provider, sleeps)

    key = await keys.key("key-1")

    assert key.key_id == "key-1"
    assert provider.requests == 2
    assert len(sleeps.waits) == 1
    assert keys.breaker.state == "closed"
    await keys.close()


async def test_a_jwks_4xx_is_not_retried_and_fails_closed() -> None:
    provider, sleeps = Provider(404, body=_jwks()), Sleeps()
    keys = _jwks_cache(provider, sleeps)

    with pytest.raises(ServiceError) as caught:
        await keys.key("key-1")

    assert caught.value.status == 503
    assert provider.requests == 1
    assert sleeps.waits == []
    assert keys.breaker.state == "closed"
    await keys.close()


async def test_a_jwks_endpoint_that_stays_down_opens_the_breaker_and_fails_fast() -> None:
    provider, sleeps = Provider(503, body=_jwks()), Sleeps()
    breaker = CircuitBreaker(failure_threshold=3, reset_after_seconds=60)
    keys = _jwks_cache(provider, sleeps, breaker=breaker)

    with pytest.raises(ServiceError) as caught:
        await keys.key("key-1")
    assert caught.value.status == 503
    assert provider.requests == 3
    assert breaker.state == "open"

    with pytest.raises(ServiceError) as again:
        await keys.key("key-1")

    assert again.value.status == 503
    assert provider.requests == 3  # refused without a request
    await keys.close()


async def test_an_open_jwks_breaker_keeps_serving_the_cached_keys() -> None:
    provider, sleeps = Provider(200, 503, body=_jwks()), Sleeps()
    breaker = CircuitBreaker(failure_threshold=1, reset_after_seconds=60)
    keys = _jwks_cache(provider, sleeps, breaker=breaker)
    await keys.key("key-1")

    # An unknown kid forces a refresh: it fails, opens the breaker, and the cache stays
    with pytest.raises(ServiceError) as caught:
        await keys.key("key-9")
    assert caught.value.status == 401
    assert breaker.state == "open"
    sent = provider.requests

    assert (await keys.key("key-1")).key_id == "key-1"
    with pytest.raises(ServiceError):
        await keys.key("key-9")
    assert provider.requests == sent
    await keys.close()
