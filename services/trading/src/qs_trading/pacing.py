"""Paced trading (task A20, plan item I2-49): a portfolio's run follows a live replay session.

A run normally goes through its environment's sessions as fast as the engine allows. A paced
run is bound to a replay session of the market service (B13): a server-side clock over an
activated replay environment that a quant plays, pauses, speeds up (1, 5 or 20 sessions a
second) and seeks. Before the engine runs session ``s`` it waits until the clock stands at
``s`` or later, so the portfolio trades in step with the session: pausing the session pauses
the portfolio, and the log only grows as the clock moves.

**Pull, not push.** The plan's paced mode read ``market.tick.v1`` from Redpanda; the tick
interface was made pull-based instead (decision log: an ordered, fingerprinted sequence the
engine pages through, so a run is exact and resumable), and the market service cut its SSE
stream for polling (DL-034). The pacer therefore polls the session's position over HTTP
(``GET /api/market/replay-sessions/{id}``, the K3 service client) and the ticks still come
from the feed with their fingerprint, so a paced run writes exactly the log an unpaced run of
the same portfolio writes, only later. Seeking the clock backwards changes nothing already
committed: the log is append-only, and the run waits until the clock passes it again.

**Waiting.** The K1 worker renews a running job's lease by itself, so a run may wait as
long as it needs to. While it waits the pacer calls ``heartbeat`` every
``heartbeat_seconds``, which the job handler wires to its progress reporter, so the run's
status shows it is alive. A clock that stays on one position for longer than
``max_idle_seconds`` (a session left paused) ends the run with :class:`PacedSessionStalled`,
a permanent failure; the committed log stays, and a new run of the portfolio resumes from it.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from qs_trading.ports.market_environment import MarketEnvironmentError

__all__ = [
    "DEFAULT_MAX_IDLE_SECONDS",
    "ClockReading",
    "PacedSessionMismatch",
    "PacedSessionStalled",
    "Pacer",
    "SessionClock",
]

DEFAULT_POLL_SECONDS = 1.0
DEFAULT_HEARTBEAT_SECONDS = 10.0
DEFAULT_MAX_IDLE_SECONDS = 3600.0


class PacedSessionMismatch(MarketEnvironmentError):
    """The replay session runs over another environment than the portfolio's."""


class PacedSessionStalled(MarketEnvironmentError):
    """The replay session's clock did not move for longer than the run may wait."""


@dataclass(frozen=True, slots=True)
class ClockReading:
    """Where a replay session's clock stands now."""

    environment_id: str
    position: int  # zero-based session index
    state: str  # "playing" or "paused"
    finished: bool


class SessionClock(Protocol):
    """Reads one replay session's clock."""

    @property
    def session_id(self) -> str: ...

    async def read(self) -> ClockReading: ...


class Pacer:
    """Holds a run back until the session clock reaches each of its sessions."""

    def __init__(
        self,
        clock: SessionClock,
        environment_id: str,
        *,
        heartbeat: Callable[[], Awaitable[None]] | None = None,
        poll_seconds: float = DEFAULT_POLL_SECONDS,
        heartbeat_seconds: float = DEFAULT_HEARTBEAT_SECONDS,
        max_idle_seconds: float = DEFAULT_MAX_IDLE_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.clock = clock
        self.environment_id = environment_id
        self.heartbeat = heartbeat
        self.poll_seconds = poll_seconds
        self.heartbeat_seconds = heartbeat_seconds
        self.max_idle_seconds = max_idle_seconds
        self._sleep = sleep
        self._monotonic = monotonic
        self.waits = 0  # polls that found the clock behind; for tests and logs

    async def _read(self) -> ClockReading:
        reading = await self.clock.read()
        if reading.environment_id != self.environment_id:
            raise PacedSessionMismatch(
                f"replay session {self.clock.session_id} runs over environment "
                f"{reading.environment_id}, the portfolio over {self.environment_id}"
            )
        return reading

    async def wait_for(self, session: int) -> None:
        """Returns once the clock stands at ``session`` or later."""
        reading = await self._read()
        if reading.position >= session:
            return
        moved_at = beat_at = self._monotonic()
        last = reading.position
        while reading.position < session:
            now = self._monotonic()
            if reading.position != last:
                moved_at, last = now, reading.position
            elif now - moved_at > self.max_idle_seconds:
                raise PacedSessionStalled(
                    f"replay session {self.clock.session_id} stayed on session {last} "
                    f"({reading.state}) for over {self.max_idle_seconds:.0f} s; the run waits for "
                    f"session {session}"
                )
            if self.heartbeat is not None and now - beat_at >= self.heartbeat_seconds:
                await self.heartbeat()
                beat_at = now
            self.waits += 1
            await self._sleep(self.poll_seconds)
            reading = await self._read()
