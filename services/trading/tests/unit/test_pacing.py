"""Paced trading (A20, I2-49): a run follows a replay session's clock. Pausing the session
holds the portfolio, playing it again lets the run go on, the paced log equals the unpaced
one, and a session over another environment or left paused too long ends the run."""

import asyncio
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from qs_trading.adapters.feed_client import FeedResponse
from qs_trading.adapters.file_environment import FileEnvironment
from qs_trading.adapters.http_environment import (
    EnvironmentNotFound,
    FeedContractViolation,
)
from qs_trading.adapters.http_session_clock import HttpSessionClock
from qs_trading.engine.core import RunSpec
from qs_trading.engine.runner import MemorySink, run_portfolio
from qs_trading.pacing import ClockReading, PacedSessionMismatch, PacedSessionStalled, Pacer
from qs_trading.ports.market_environment import EnvironmentRef

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/environments/two_symbols_10_sessions.json"
ENV_ID = "5d0c6c1e-7a14-4a14-8a14-000000000001"
SESSIONS = 10


def _spec() -> RunSpec:
    return RunSpec(
        portfolio_id=uuid.UUID("00000000-0000-4000-8000-0000000000a3"),
        strategy_kind="momentum",
        strategy_params={"lookback": 2, "top_n": 1, "rebalance_every": 2, "max_position": "0.9"},
        initial_capital=Decimal("10000"),
        cost_model={"fixed": "1.00", "per_share": "0.01", "pct": "0.0005"},
        slippage_model={"kind": "volume", "bps": "20"},
        environment=EnvironmentRef("replay", ENV_ID),
    )


class ScriptedClock:
    """A replay session whose readings come from a script; the last one repeats."""

    def __init__(self, readings: list[ClockReading]) -> None:
        self.readings = readings
        self.reads = 0

    @property
    def session_id(self) -> str:
        return "session-1"

    async def read(self) -> ClockReading:
        reading = self.readings[min(self.reads, len(self.readings) - 1)]
        self.reads += 1
        return reading


def _at(position: int, state: str = "playing", env: str = ENV_ID) -> ClockReading:
    return ClockReading(environment_id=env, position=position, state=state, finished=False)


class FakeTime:
    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.now += seconds


def _pacer(clock: ScriptedClock, time: FakeTime, **options: object) -> Pacer:
    return Pacer(
        clock,
        ENV_ID,
        sleep=time.sleep,
        monotonic=time.monotonic,
        **options,  # type: ignore[arg-type]
    )


def test_a_paced_run_writes_the_same_log_as_an_unpaced_one() -> None:
    async def scenario() -> None:
        plain = MemorySink()
        await run_portfolio(_spec(), FileEnvironment(FIXTURE), plain)

        # The clock moves one session every second poll, so the run keeps catching up to it
        clock = ScriptedClock([_at(i) for i in range(SESSIONS) for _ in range(2)])
        time = FakeTime()
        pacer = _pacer(clock, time)
        paced = MemorySink()
        await run_portfolio(_spec(), FileEnvironment(FIXTURE), paced, gate=pacer.wait_for)
        assert [e.hash for e in paced.events] == [e.hash for e in plain.events]
        assert pacer.waits > 0

    asyncio.run(scenario())


def test_pausing_the_session_holds_the_portfolio_and_playing_releases_it() -> None:
    async def scenario() -> None:
        # Plays to session 3, stays paused there for 20 polls, then plays to the end
        script = [_at(i) for i in range(4)] + [_at(3, "paused")] * 20
        script += [_at(i) for i in range(4, SESSIONS)]
        clock = ScriptedClock(script)
        time = FakeTime()
        sink = MemorySink()
        committed_while_paused: list[int] = []

        async def gate(session: int) -> None:
            await pacer.wait_for(session)
            reading = clock.readings[min(clock.reads - 1, len(clock.readings) - 1)]
            if reading.state == "paused":
                committed_while_paused.append(session)

        pacer = _pacer(clock, time)
        await run_portfolio(_spec(), FileEnvironment(FIXTURE), sink, gate=gate)
        assert sink.sessions_committed == SESSIONS
        # Only sessions the clock had already reached ran while it was paused
        assert all(session <= 3 for session in committed_while_paused)
        assert time.now >= 20  # it really waited out the pause

    asyncio.run(scenario())


def test_the_run_stops_at_the_clock_and_goes_no_further() -> None:
    async def scenario() -> None:
        clock = ScriptedClock([_at(4, "paused")])
        time = FakeTime()
        sink = MemorySink()
        pacer = _pacer(clock, time, max_idle_seconds=30.0)
        with pytest.raises(PacedSessionStalled, match="stayed on session 4"):
            await run_portfolio(_spec(), FileEnvironment(FIXTURE), sink, gate=pacer.wait_for)
        # Sessions 0 to 4 committed; 5 waited for the clock until the run gave up
        assert sink.sessions_committed == 5

    asyncio.run(scenario())


def test_a_session_over_another_environment_is_refused() -> None:
    async def scenario() -> None:
        pacer = _pacer(ScriptedClock([_at(0, env="another")]), FakeTime())
        with pytest.raises(PacedSessionMismatch):
            await pacer.wait_for(0)

    asyncio.run(scenario())


def test_the_heartbeat_keeps_a_waiting_run_alive() -> None:
    async def scenario() -> None:
        beats: list[float] = []
        time = FakeTime()

        async def heartbeat() -> None:
            beats.append(time.now)

        script = [_at(0, "paused")] * 45 + [_at(1)]
        pacer = _pacer(ScriptedClock(script), time, heartbeat=heartbeat, heartbeat_seconds=10.0)
        await pacer.wait_for(1)
        assert beats == [10.0, 20.0, 30.0, 40.0]

    asyncio.run(scenario())


class ScriptedFeed:
    def __init__(self, response: FeedResponse) -> None:
        self.response = response
        self.paths: list[str] = []

    async def get(self, path: str, params: object = None) -> FeedResponse:
        self.paths.append(path)
        return self.response


def _session_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "id": "s1",
        "environment_id": ENV_ID,
        "state": "playing",
        "speed": 5,
        "position": 7,
        "session_count": 10,
        "finished": False,
    }
    body.update(overrides)
    return body


def test_the_http_clock_reads_the_market_services_replay_session() -> None:
    feed = ScriptedFeed(FeedResponse(200, {}, _session_body()))
    reading = asyncio.run(HttpSessionClock(feed, "s1").read())
    assert reading == ClockReading(ENV_ID, 7, "playing", False)
    assert feed.paths == ["/api/market/replay-sessions/s1"]


@pytest.mark.parametrize(
    "body", [_session_body(position=-1), _session_body(position="7"), _session_body(state="x")]
)
def test_the_http_clock_refuses_an_answer_that_breaks_the_contract(
    body: dict[str, object],
) -> None:
    feed = ScriptedFeed(FeedResponse(200, {}, body))
    with pytest.raises(FeedContractViolation):
        asyncio.run(HttpSessionClock(feed, "s1").read())


def test_an_unknown_session_is_permanent() -> None:
    feed = ScriptedFeed(FeedResponse(404, {}, {"detail": "No replay session has this id."}))
    with pytest.raises(EnvironmentNotFound):
        asyncio.run(HttpSessionClock(feed, "s1").read())
