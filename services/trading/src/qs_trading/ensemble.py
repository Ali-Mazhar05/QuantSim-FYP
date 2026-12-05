"""Ensemble backtest (task A20, plan item I2-48): one portfolio's spec run over the first
K paths of a synthetic run, giving the distribution of its terminal returns.

A portfolio bound to path ``p`` of simulation run ``r`` normally runs that one path. An
ensemble runs the same spec (strategy, parameters, capital, costs, slippage) over paths
``0 .. K-1`` of ``r`` (``1 <= K <=`` :data:`MAX_ENSEMBLE_PATHS`), each in memory with the
pure :class:`~qs_trading.engine.core.Engine`, and keeps one :class:`PathOutcome` per path:
its source fingerprint, the hash its log would end on, the final value and the total
return. Nothing goes into the portfolio's own trade log: the ensemble is a study of the
spec, not a run of the portfolio.

**Determinism.** Each path is a pure function of the spec and the path's ticks, and a
simulation run's paths are fixed by its seed (B10, sharded seeds), so the same spec over
the same run always gives the same outcomes. :func:`distribution_hash` condenses them
(path, fingerprint, final hash, final value, in path order) into one ``sha256:`` value, so
two ensembles can be shown to agree by comparing one string.

**Statistics** (:func:`summarise`). Exact in ``Decimal`` where the arithmetic allows it:
mean, median, lowest and highest total return, and P(loss) = the share of paths that end
below the initial capital. VaR and CVaR at 95 % come from the shared metrics library (K6,
``qs_quant.metrics.var_cvar``, historical, positive numbers are losses) over the terminal
returns; K6 needs at least 20 returns, so they stay ``None`` for a smaller ensemble.
Every ratio is rounded half-even to 12 places, the ``Numeric(20, 12)`` the tables store.

:func:`histogram` bins the terminal returns into equal-width bins between the lowest and
the highest, for the frontend's chart; it is computed when the ensemble is read, from the
stored outcomes, so the bin count can change without touching stored data.
"""

import dataclasses
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_EVEN, Decimal

from qs_quant import metrics as k6
from qs_trading.engine.core import Engine, RunSpec
from qs_trading.engine.runner import load_ticks
from qs_trading.metrics import RATIO_PLACES, to_ratio
from qs_trading.ports.market_environment import EnvironmentRef, MarketEnvironment

__all__ = [
    "DEFAULT_BINS",
    "MAX_ENSEMBLE_PATHS",
    "Bin",
    "EnsembleSummary",
    "NotASimulation",
    "PathOutcome",
    "distribution_hash",
    "histogram",
    "path_spec",
    "run_path",
    "summarise",
]

MAX_ENSEMBLE_PATHS = 100
"""The most paths one ensemble runs (I2-48: K <= 100)."""

DEFAULT_BINS = 20
"""Histogram bins when none are asked for."""

VAR_CONFIDENCE = 0.95


class NotASimulation(ValueError):
    """Only a portfolio bound to a simulation run can be run as an ensemble."""


def _ratio(value: Decimal) -> Decimal:
    return value.quantize(RATIO_PLACES, rounding=ROUND_HALF_EVEN)


@dataclass(frozen=True, slots=True)
class PathOutcome:
    """How the spec ended on one path."""

    path_index: int
    source_fingerprint: str
    sessions: int
    final_value: Decimal
    total_return: Decimal  # final_value / initial_capital - 1, 12 places
    final_hash: str


@dataclass(frozen=True, slots=True)
class EnsembleSummary:
    """The distribution of the terminal returns of an ensemble."""

    paths: int
    mean_return: Decimal
    median_return: Decimal
    min_return: Decimal
    max_return: Decimal
    p_loss: Decimal  # share of paths ending below the initial capital
    var_95: Decimal | None  # K6 historical VaR of the terminal returns; None below 20 paths
    cvar_95: Decimal | None
    distribution_hash: str


@dataclass(frozen=True, slots=True)
class Bin:
    """``count`` returns fall in ``[lower, upper)`` (the last bin also holds ``upper``)."""

    lower: Decimal
    upper: Decimal
    count: int


def path_spec(spec: RunSpec, path_index: int) -> RunSpec:
    """The portfolio's spec moved to another path of its simulation run."""
    environment = spec.environment
    if environment.env_type != "simulation":
        raise NotASimulation(
            f"portfolio {spec.portfolio_id} runs on a replay; an ensemble needs a simulation run"
        )
    return dataclasses.replace(
        spec, environment=EnvironmentRef("simulation", environment.env_id, path_index)
    )


async def run_path(spec: RunSpec, environment: MarketEnvironment) -> PathOutcome:
    """Runs ``spec`` over every tick of ``environment`` in memory and returns how it ended.
    The environment is activated (its fingerprint frozen) and every page must carry that
    fingerprint, as in a portfolio's own run."""
    if environment.ref != spec.environment:
        raise ValueError(f"the environment is {environment.ref}, the spec wants {spec}")
    fingerprint = await environment.activate()
    engine = Engine.prepare(spec, fingerprint, await load_ticks(environment, fingerprint))
    results = engine.run()
    final = results[-1].state
    if final.last_hash is None or final.last_value is None:
        raise RuntimeError("a complete run has a log and a value")
    capital = engine.run_started.initial_capital
    path_index = spec.environment.path_index
    assert path_index is not None  # a simulation spec, checked by path_spec
    return PathOutcome(
        path_index=path_index,
        source_fingerprint=fingerprint,
        sessions=len(engine.sessions),
        final_value=final.last_value,
        total_return=_ratio(final.last_value / capital - 1),
        final_hash=final.last_hash,
    )


def distribution_hash(outcomes: Sequence[PathOutcome]) -> str:
    """``sha256:`` over the outcomes in path order: equal hashes mean the same paths ended
    on the same logs with the same values."""
    rows = [
        [o.path_index, o.source_fingerprint, o.final_hash, format(o.final_value, "f")]
        for o in sorted(outcomes, key=lambda o: o.path_index)
    ]
    canonical = json.dumps(rows, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()


def _median(ordered: Sequence[Decimal]) -> Decimal:
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2


def summarise(outcomes: Sequence[PathOutcome], initial_capital: Decimal) -> EnsembleSummary:
    """The distribution of ``outcomes`` (at least one)."""
    if not outcomes:
        raise ValueError("an ensemble needs at least one path")
    returns = sorted(o.total_return for o in outcomes)
    count = len(returns)
    losses = sum(1 for o in outcomes if o.final_value < initial_capital)
    var = cvar = None
    if count >= k6.MIN_RETURNS:
        raw_var, raw_cvar = k6.var_cvar([float(r) for r in returns], VAR_CONFIDENCE)
        var, cvar = to_ratio(raw_var), to_ratio(raw_cvar)
    return EnsembleSummary(
        paths=count,
        mean_return=_ratio(sum(returns, Decimal(0)) / count),
        median_return=_ratio(_median(returns)),
        min_return=returns[0],
        max_return=returns[-1],
        p_loss=_ratio(Decimal(losses) / count),
        var_95=var,
        cvar_95=cvar,
        distribution_hash=distribution_hash(outcomes),
    )


def histogram(returns: Sequence[Decimal], bins: int = DEFAULT_BINS) -> list[Bin]:
    """``returns`` in ``bins`` equal-width bins from the lowest to the highest; one bin
    when they are all equal, none when there are no returns."""
    if bins < 1:
        raise ValueError("a histogram needs at least one bin")
    if not returns:
        return []
    low, high = min(returns), max(returns)
    if low == high:
        return [Bin(_ratio(low), _ratio(high), len(returns))]
    width = (high - low) / bins
    edges = [_ratio(low + width * i) for i in range(bins)] + [_ratio(high)]
    counts = [0] * bins
    for value in returns:
        index = min(int((value - low) / width), bins - 1)
        counts[index] += 1
    return [Bin(edges[i], edges[i + 1], counts[i]) for i in range(bins)]
