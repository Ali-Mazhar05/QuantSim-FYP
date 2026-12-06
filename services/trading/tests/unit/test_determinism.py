"""A-NFR-06: the same inputs give a byte-identical log and hash. Three runs of one spec on
one environment are compared event by event: the canonical bytes that are hashed (payload,
type, version, seq, event time and portfolio), the previous hash and the hash, not only the
final hash."""

import uuid
from decimal import Decimal
from pathlib import Path

from qs_trading.adapters.file_environment import FileEnvironment
from qs_trading.domain.hashing import canonical_event, chain_hash
from qs_trading.engine.core import LoggedEvent, RunSpec
from qs_trading.engine.runner import MemorySink, RunResult, run_portfolio
from qs_trading.ports.market_environment import EnvironmentRef

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/environments/two_symbols_10_sessions.json"
SPEC = RunSpec(
    portfolio_id=uuid.UUID("0a140000-0000-4000-8000-000000000006"),
    strategy_kind="momentum",
    strategy_params={"lookback": 2, "top_n": 1, "rebalance_every": 2, "max_position": "0.9"},
    initial_capital=Decimal("10000"),
    cost_model={"fixed": "1.00", "per_share": "0.01", "pct": "0.0005"},
    slippage_model={"kind": "volume", "bps": "20"},
    environment=EnvironmentRef("replay", "5d0c6c1e-7a14-4a14-8a14-000000000001"),
)
RERUNS = 3

type Row = tuple[bytes, str | None, str]


def _canonical(event: LoggedEvent) -> bytes:
    return canonical_event(
        portfolio_id=event.portfolio_id,
        seq=event.seq,
        event_type=event.type.value,
        version=event.version,
        payload=event.payload_json,
        event_time=event.event_time,
    )


async def _run() -> tuple[RunResult, list[Row]]:
    sink = MemorySink()
    # A fresh adapter each time: nothing is shared between the runs but the inputs
    result = await run_portfolio(SPEC, FileEnvironment(FIXTURE), sink)
    return result, [(_canonical(e), e.prev_hash, e.hash) for e in sink.events]


async def test_three_reruns_give_byte_identical_events_and_hashes() -> None:
    runs = [await _run() for _ in range(RERUNS)]
    (first_result, first_log), *others = runs
    assert len(first_log) > 2 * 10  # every session logs at least a tick and a valuation
    for result, rows in others:
        assert len(rows) == len(first_log)
        for index, (row, expected) in enumerate(zip(rows, first_log, strict=True)):
            assert row[0] == expected[0], f"canonical bytes differ at event {index + 1}"
            assert row[1:] == expected[1:], f"hashes differ at event {index + 1}"
        assert (result.final_seq, result.final_hash, result.final_value) == (
            first_result.final_seq,
            first_result.final_hash,
            first_result.final_value,
        )
        assert result.source_fingerprint == first_result.source_fingerprint


async def test_each_hash_is_the_chain_over_the_canonical_bytes() -> None:
    _, rows = await _run()
    previous: str | None = None
    for canonical, prev_hash, digest in rows:
        assert prev_hash == previous
        assert digest == chain_hash(previous, canonical)
        previous = digest
