"""Ensemble backtest maths (A20, I2-48): one spec over several simulation paths, the same
seed giving the same distribution, and the statistics of the terminal returns."""

import asyncio
import uuid
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import pytest

from qs_quant import metrics as k6
from qs_trading.adapters.file_environment import FileEnvironment
from qs_trading.engine.core import Engine, RunSpec
from qs_trading.engine.runner import load_ticks
from qs_trading.ensemble import (
    MAX_ENSEMBLE_PATHS,
    Bin,
    NotASimulation,
    PathOutcome,
    distribution_hash,
    histogram,
    path_spec,
    run_path,
    summarise,
)
from qs_trading.metrics import to_ratio
from qs_trading.ports.market_environment import EnvironmentRef

SYNTHETIC = Path(__file__).resolve().parents[1] / "fixtures/contracts/synthetic_ticks.json"
RUN_ID = "91fc2771-788d-5a18-99f9-b724c10ea8c8"
PATHS = 3
CAPITAL = Decimal("10000.00")


def _spec(path_index: int | None = 0, env_type: str = "simulation") -> RunSpec:
    environment = (
        EnvironmentRef("simulation", RUN_ID, path_index)
        if env_type == "simulation"
        else EnvironmentRef("replay", RUN_ID)
    )
    return RunSpec(
        portfolio_id=uuid.UUID("00000000-0000-4000-8000-0000000000a2"),
        strategy_kind="momentum",
        strategy_params={"lookback": 5, "top_n": 1, "rebalance_every": 5, "max_position": "0.9"},
        initial_capital=CAPITAL,
        cost_model={"fixed": "1.00", "per_share": "0.01", "pct": "0.0005"},
        slippage_model={"kind": "fixed_bps", "bps": "5"},
        environment=environment,
    )


async def _ensemble(paths: int = PATHS) -> list[PathOutcome]:
    outcomes = []
    for index in range(paths):
        spec = path_spec(_spec(), index)
        outcomes.append(await run_path(spec, FileEnvironment(SYNTHETIC, path_index=index)))
    return outcomes


def _outcome(index: int, total_return: str, final_value: str = "10000.00") -> PathOutcome:
    return PathOutcome(
        path_index=index,
        source_fingerprint="xxh3:0",
        sessions=60,
        final_value=Decimal(final_value),
        total_return=Decimal(total_return),
        final_hash=f"hash-{index}",
    )


def test_path_spec_moves_the_spec_to_another_path_of_the_same_run() -> None:
    moved = path_spec(_spec(0), 2)
    assert moved.environment == EnvironmentRef("simulation", RUN_ID, 2)
    assert moved.strategy_params == _spec().strategy_params
    assert moved.portfolio_id == _spec().portfolio_id


def test_a_replay_portfolio_cannot_be_run_as_an_ensemble() -> None:
    with pytest.raises(NotASimulation):
        path_spec(_spec(env_type="replay"), 0)


def test_each_path_ends_where_the_engine_ends_on_that_path() -> None:
    async def scenario() -> None:
        outcomes = await _ensemble()
        assert [o.path_index for o in outcomes] == [0, 1, 2]
        for outcome in outcomes:
            environment = FileEnvironment(SYNTHETIC, path_index=outcome.path_index)
            fingerprint = await environment.activate()
            engine = Engine.prepare(
                path_spec(_spec(), outcome.path_index),
                fingerprint,
                await load_ticks(environment, fingerprint),
            )
            final = engine.run()[-1].state
            assert outcome.final_hash == final.last_hash
            assert outcome.final_value == final.last_value
            assert outcome.sessions == 60
            assert outcome.source_fingerprint == "xxh3:23276fd99c1dff797c94878a6340a06a"
            assert outcome.total_return == (outcome.final_value / CAPITAL - 1).quantize(
                Decimal("1e-12")
            )

    asyncio.run(scenario())


def test_the_same_seed_gives_the_same_distribution() -> None:
    async def scenario() -> None:
        first, second = await _ensemble(), await _ensemble()
        assert first == second
        assert distribution_hash(first) == distribution_hash(second)
        assert summarise(first, CAPITAL) == summarise(second, CAPITAL)
        # The paths differ from each other, so the distribution is not one point
        assert len({o.final_hash for o in first}) == PATHS

    asyncio.run(scenario())


def test_the_distribution_hash_ignores_order_but_sees_any_change() -> None:
    outcomes = [_outcome(0, "0.1"), _outcome(1, "-0.2", "8000.00")]
    assert distribution_hash(outcomes) == distribution_hash(list(reversed(outcomes)))
    changed = [outcomes[0], _outcome(1, "-0.2", "8000.01")]
    assert distribution_hash(changed) != distribution_hash(outcomes)
    assert distribution_hash(outcomes).startswith("sha256:")


def test_summary_statistics_are_exact() -> None:
    outcomes = [
        _outcome(0, "0.100000000000", "11000.00"),
        _outcome(1, "-0.050000000000", "9500.00"),
        _outcome(2, "0.000000000000", "10000.00"),
        _outcome(3, "-0.250000000000", "7500.00"),
    ]
    summary = summarise(outcomes, CAPITAL)
    assert summary.paths == 4
    assert summary.mean_return == Decimal("-0.050000000000")
    assert summary.median_return == Decimal("-0.025000000000")
    assert (summary.min_return, summary.max_return) == (Decimal("-0.25"), Decimal("0.1"))
    # Ending exactly on the initial capital is not a loss
    assert summary.p_loss == Decimal("0.500000000000")
    # K6 needs 20 returns: no VaR for four paths
    assert (summary.var_95, summary.cvar_95) == (None, None)


def test_var_and_cvar_come_from_k6_once_there_are_20_paths() -> None:
    returns = [f"{(i - 12) / 100:.12f}" for i in range(25)]
    outcomes = [
        _outcome(i, r, format(CAPITAL * (1 + Decimal(r)), ".2f")) for i, r in enumerate(returns)
    ]
    summary = summarise(outcomes, CAPITAL)
    var, cvar = k6.var_cvar([float(r) for r in sorted(Decimal(r) for r in returns)], 0.95)
    assert summary.var_95 == to_ratio(var)
    assert summary.cvar_95 == to_ratio(cvar)
    assert summary.var_95 is not None and summary.cvar_95 is not None
    assert summary.cvar_95 >= summary.var_95 > 0
    assert summary.p_loss == Decimal(12) / 25


def test_an_ensemble_has_at_least_one_path() -> None:
    with pytest.raises(ValueError, match="at least one path"):
        summarise([], CAPITAL)
    assert MAX_ENSEMBLE_PATHS == 100


def test_histogram_bins_cover_the_range_and_count_every_return() -> None:
    returns = [Decimal(x) for x in ("-0.2", "-0.1", "0", "0.05", "0.1", "0.2")]
    bins = histogram(returns, 4)
    assert len(bins) == 4
    assert bins[0].lower == Decimal("-0.2") and bins[-1].upper == Decimal("0.2")
    assert sum(b.count for b in bins) == len(returns)
    # The highest return falls in the last bin, not past it
    assert bins[-1].count == 2
    for before, after in pairwise(bins):
        assert before.upper == after.lower


def test_histogram_of_equal_returns_is_one_bin_and_of_none_is_empty() -> None:
    same = [Decimal("0.01")] * 3
    assert histogram(same, 10) == [Bin(Decimal("0.01"), Decimal("0.01"), 3)]
    assert histogram([], 10) == []
    with pytest.raises(ValueError):
        histogram(same, 0)
