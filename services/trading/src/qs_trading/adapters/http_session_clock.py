"""The :class:`~qs_trading.pacing.SessionClock` over the market service's replay sessions
(task A20, I2-49; Lane B's B13)::

    GET /api/market/replay-sessions/{id}

read through the same :class:`~qs_trading.adapters.feed_client.FeedClient` as the replay feed
(K3's ``ServiceClient`` with the trading service's token; ``view_market_data`` is enough).
Statuses mean what they mean for the feeds (:mod:`qs_trading.adapters.http_environment`):
404 is a session that does not exist, 401 and 403 a refused token, other 4xx permanent,
429 and 5xx transient. An answer without a whole ``position``, a ``state`` or an
``environment_id`` breaks the contract.
"""

from collections.abc import Mapping
from typing import Any
from urllib.parse import quote

from qs_trading.adapters.feed_client import FeedClient
from qs_trading.adapters.http_environment import FeedContractViolation, check_response
from qs_trading.pacing import ClockReading

__all__ = ["HttpSessionClock"]


class HttpSessionClock:
    def __init__(self, client: FeedClient, session_id: str) -> None:
        self._client = client
        self._session_id = session_id

    @property
    def session_id(self) -> str:
        return self._session_id

    async def read(self) -> ClockReading:
        what = f"replay session {self._session_id}"
        response = await self._client.get(
            f"/api/market/replay-sessions/{quote(self._session_id, safe='')}"
        )
        check_response(response, what)
        body: Any = response.body
        if not isinstance(body, Mapping):
            raise FeedContractViolation(f"{what}: the answer is not an object")
        position = body.get("position")
        state = body.get("state")
        environment = body.get("environment_id")
        if isinstance(position, bool) or not isinstance(position, int) or position < 0:
            raise FeedContractViolation(f"{what}: position {position!r} is not a whole number")
        if state not in ("playing", "paused"):
            raise FeedContractViolation(f"{what}: state {state!r} is not playing or paused")
        if not isinstance(environment, str) or not environment:
            raise FeedContractViolation(f"{what}: no environment_id")
        return ClockReading(
            environment_id=environment,
            position=position,
            state=state,
            finished=body.get("finished") is True,
        )
