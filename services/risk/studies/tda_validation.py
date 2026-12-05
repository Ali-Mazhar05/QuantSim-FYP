"""C16: the TDA validation study (C-FR-17, every estimate with its interval and n: C-NFR-14).

Run from services/risk after ``studies/fetch_validation_inputs.py`` has saved the inputs
(about 10 to 30 minutes, most of it the bootstrap and the null models):

    uv run --frozen python -m studies.tda_validation --workers 4

It reads the JSON files in ``studies/data/`` and writes ``docs/report/tda-validation.md`` and
``docs/report/figures/tda-*.png``. All randomness comes from one generator,
``numpy.random.default_rng(20261)``, drawn in a fixed order, so a run is repeatable; the worker
count does not change the result. Every TDA stage is the service's own pure code in
``qs_risk.domain.tda``, as the job runs it (clean, distance, Rips persistence, H1 landscape,
L1 norm, score, transitions).

1. Sensitivity: the score series for every window length and step; Spearman rank correlation
   with the 60/5 baseline on shared window end dates, and the Jaccard overlap of the flagged
   windows.
2. Bootstrap: 200 baskets of 32 of the 40 names, drawn without replacement, scored on the
   sub-matrices of the saved 60/5 windows; the 5 to 95% band of the score per window.
3. Event study: the score around four stress periods, and its Spearman correlation with the
   realised volatility of the equal-weight basket over the next 20 sessions.
4. Null models: returns shuffled in time per asset, and dates shuffled jointly; the rolling
   correlations recomputed by the market service's rule (C4); a permutation test of the mean L1.

Intervals: a moving-block bootstrap (Kuensch 1989) for statistics over overlapping windows, and
percentiles of the resamples or permutations otherwise.
"""

import argparse
import json
import math
import os
import platform
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime
from importlib.metadata import version
from itertools import pairwise
from pathlib import Path
from typing import Any

import numpy as np
import scipy
from matplotlib.axes import Axes
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from numpy.typing import NDArray
from scipy import stats

from qs_risk.domain.tda import GRID, MIN_ASSETS
from qs_risk.domain.tda.distance import clean_window, correlation_distance
from qs_risk.domain.tda.landscape import landscape_distance, landscapes, norms
from qs_risk.domain.tda.persistence import rips_diagrams
from qs_risk.domain.tda.score import scores
from qs_risk.domain.tda.transition import transitions
from qs_risk.ports import CorrelationWindow, parse_window

SEED = 20261
LENGTHS = (40, 60, 90, 120)
STEPS = (1, 5, 10)
BASELINE = (60, 5)
RESAMPLES = 200
SUBSET = 32
PERMUTATIONS = 200
HORIZON = 20  # sessions of realised volatility after a window ends
BLOCK = 20  # moving-block length
BLOCK_RESAMPLES = 2_000
SESSIONS_PER_YEAR = 252
EPOCH = date(1970, 1, 1)
CONSTANT = "constant_series"  # C4's reason for a constant series
EVENTS: tuple[tuple[str, date, date], ...] = (
    ("Aug 2015", date(2015, 8, 1), date(2015, 8, 31)),
    ("Dec 2018", date(2018, 12, 1), date(2018, 12, 31)),
    ("Feb-Mar 2020", date(2020, 2, 1), date(2020, 3, 31)),
    ("2022", date(2022, 1, 1), date(2022, 12, 31)),
)

SERVICE = Path(__file__).resolve().parents[1]
REPO = SERVICE.parents[1]
DATA = SERVICE / "studies" / "data"
REPORT = REPO / "docs" / "report" / "tda-validation.md"
FIGURES = REPO / "docs" / "report" / "figures"

# Figure colours: one blue series, red for the observed value, greys for context
BLUE = "#257de0"
RED = "#ec4647"
GREY = "#9c9c9c"
TEXT = "#191919"
MUTED = "#666666"

type Floats = NDArray[np.float64]
type Config = tuple[int, int]


# --------------------------------------------------------------------------- input files


def windows_file(data: Path, length: int, step: int) -> Path:
    return data / f"windows-{length}-{step}.json"


def returns_file(data: Path) -> Path:
    return data / "returns.json"


def window_json(window: CorrelationWindow) -> dict[str, Any]:
    """A window in the market service's response shape (C4), which ``parse_window`` reads."""
    return {
        "start": window.start.isoformat(),
        "end": window.end.isoformat(),
        "n_obs": window.n_obs,
        "fingerprint": window.fingerprint,
        "symbols": list(window.symbols),
        "matrix": [[None if math.isnan(v) else f"{v:.8f}" for v in row] for row in window.matrix],
        "unavailable": [{"row": s, "column": s, "reason": r} for s, r in window.reasons.items()],
    }


def dump_windows(
    path: Path,
    windows: Sequence[CorrelationWindow],
    *,
    instrument_ids: Sequence[str],
    start: date,
    end: date,
    length: int,
    step: int,
    fetched: date,
) -> None:
    """The windows of one (length, step), in the shape ``adapters.file_correlations`` reads."""
    document = {
        "meta": {
            "fetched": fetched.isoformat(),
            "request": {
                "instrument_ids": list(instrument_ids),
                "rolling": {
                    "length": length,
                    "step": step,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                },
            },
        },
        "windows": [window_json(w) for w in windows],
    }
    _write_json(path, document)


def dump_returns(
    path: Path, returns: Mapping[str, Sequence[tuple[date, float | None]]], *, fetched: date
) -> None:
    """Daily adjusted log returns per symbol, ``null`` where the market has none."""
    document = {
        "meta": {"fetched": fetched.isoformat()},
        "returns": {
            symbol: [[d.isoformat(), None if v is None else repr(v)] for d, v in rows]
            for symbol, rows in returns.items()
        },
    }
    _write_json(path, document)


def _write_json(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, separators=(",", ":")), encoding="utf-8")


@dataclass(frozen=True, eq=False)
class Returns:
    """Daily adjusted log returns: one row per session, one column per symbol, NaN if missing."""

    sessions: tuple[date, ...]
    symbols: tuple[str, ...]
    values: Floats


@dataclass(frozen=True, eq=False)
class Inputs:
    windows: dict[Config, list[CorrelationWindow]]
    returns: Returns
    fetched: str


def load_windows(path: Path) -> list[CorrelationWindow]:
    document = json.loads(path.read_text(encoding="utf-8"))
    return [parse_window(w) for w in document["windows"]]


def load_returns(path: Path) -> tuple[Returns, str]:
    document = json.loads(path.read_text(encoding="utf-8"))
    rows: dict[str, dict[date, float]] = {
        symbol: {date.fromisoformat(d): math.nan if v is None else float(v) for d, v in series_rows}
        for symbol, series_rows in document["returns"].items()
    }
    symbols = tuple(sorted(rows))
    sessions = tuple(sorted(set().union(*(set(r) for r in rows.values()))))
    values = np.full((len(sessions), len(symbols)), math.nan)
    position = {d: i for i, d in enumerate(sessions)}
    for j, symbol in enumerate(symbols):
        for d, v in rows[symbol].items():
            values[position[d], j] = v
    return Returns(sessions, symbols, values), str(document["meta"]["fetched"])


def load_inputs(data: Path) -> Inputs:
    windows = {
        (length, step): load_windows(windows_file(data, length, step))
        for length in LENGTHS
        for step in STEPS
    }
    returns, fetched = load_returns(returns_file(data))
    return Inputs(windows, returns, fetched)


# --------------------------------------------------------------------------- C4's rule


def shared_sessions(returns: Returns) -> tuple[tuple[date, ...], Floats]:
    """C4's inner join: the sessions on which every symbol has a finite return."""
    keep = np.all(np.isfinite(returns.values), axis=1)
    days = tuple(d for d, k in zip(returns.sessions, keep, strict=True) if k)
    return days, returns.values[keep]


def rolling_correlations(values: Floats, length: int, step: int) -> list[Floats]:
    """The Pearson correlation matrices of C4 (``services/market/src/qs_market/correlation.py``)
    over the aligned returns: windows of ``length`` sessions every ``step`` sessions from the
    first, only whole windows; NaN in the row and column of a series constant over the window;
    values clamped to [-1, 1] and rounded to 8 decimals as C4 writes them."""
    count = 0 if len(values) < length else (len(values) - length) // step + 1
    result = []
    for i in range(count):
        x = values[i * step : i * step + length]
        centred = x - x.mean(axis=0)
        squares = (centred * centred).sum(axis=0)
        constant = (x.max(axis=0) == x.min(axis=0)) | (squares <= 0)
        with np.errstate(divide="ignore", invalid="ignore"):
            rho = (centred.T @ centred) / np.sqrt(np.outer(squares, squares))
        rho = np.round(np.clip(rho, -1.0, 1.0), 8)
        np.fill_diagonal(rho, 1.0)
        rho[constant, :] = math.nan
        rho[:, constant] = math.nan
        result.append(rho)
    return result


# --------------------------------------------------------------------------- the pipeline


@dataclass(frozen=True, eq=False)
class Topology:
    """One window after the TDA stages: its H1 landscape and L1 norm, or why it was skipped."""

    l1: float | None
    levels: Floats | None
    skipped: str | None


def topology(matrix: Floats, symbols: Sequence[str], reasons: Mapping[str, str]) -> Topology:
    """Clean, distance, Rips persistence, the H1 landscape and its L1 norm, as the job does."""
    cells = [[None if math.isnan(v) else float(v) for v in row] for row in matrix]
    clean = clean_window(cells, list(symbols), dict(reasons))
    if clean.skipped_reason is not None:
        return Topology(None, None, clean.skipped_reason)
    diagrams = rips_diagrams(correlation_distance(clean.rho))
    levels = landscapes(diagrams.h1, GRID)
    l1, _ = norms(levels, GRID)
    return Topology(l1, levels, None)


@dataclass(frozen=True, eq=False)
class Series:
    """The score and transition flag of every window of one analysis, by window end date."""

    ends: tuple[date, ...]
    l1: tuple[float | None, ...]
    scores: tuple[float | None, ...]
    flagged: tuple[bool, ...]


def series(ends: Sequence[date], tops: Sequence[Topology], step: int) -> Series:
    """The scores (ADR 07 D6) and transitions (D7) of consecutive windows."""
    window_scores = scores([t.l1 for t in tops], step, [t.skipped for t in tops])
    distances: list[float | None] = [None]
    for a, b in pairwise(tops):
        if a.levels is None or b.levels is None:
            distances.append(None)
        else:
            distances.append(landscape_distance(a.levels, b.levels, GRID))
    found = transitions(distances)
    return Series(
        tuple(ends),
        tuple(t.l1 for t in tops),
        tuple(s.value for s in window_scores),
        tuple(t is not None and t.flagged for t in found),
    )


def window_series(windows: Sequence[CorrelationWindow], step: int) -> Series:
    tops = [topology(w.matrix, w.symbols, w.reasons) for w in windows]
    return series([w.end for w in windows], tops, step)


# --------------------------------------------------------------------------- parallel work

_SHARED: dict[str, Any] = {}


def _share(shared: dict[str, Any]) -> None:
    _SHARED.clear()
    _SHARED.update(shared)


def run_tasks[T, R](
    fn: Callable[[T], R], tasks: Sequence[T], shared: dict[str, Any], workers: int
) -> list[R]:
    """``fn`` over ``tasks`` in order, in ``workers`` processes that each hold ``shared``."""
    if workers <= 1:
        _share(shared)
        return [fn(t) for t in tasks]
    with ProcessPoolExecutor(workers, initializer=_share, initargs=(shared,)) as pool:
        return list(pool.map(fn, tasks))


def _config_series(config: Config) -> Series:
    return window_series(_SHARED["windows"][config], config[1])


def _subset_scores(names: tuple[str, ...]) -> tuple[float | None, ...]:
    """The scores of the baseline windows restricted to ``names``."""
    windows: list[CorrelationWindow] = _SHARED["windows"]
    tops = []
    for w in windows:
        index = [w.symbols.index(s) for s in names]
        reasons = {s: r for s, r in w.reasons.items() if s in names}
        tops.append(topology(w.matrix[np.ix_(index, index)], names, reasons))
    return series([w.end for w in windows], tops, BASELINE[1]).scores


def mean_l1(values: Floats, symbols: Sequence[str], length: int, step: int) -> float:
    """The mean L1 norm over the analysed windows of the rolling correlations of ``values``."""
    found = []
    for rho in rolling_correlations(values, length, step):
        reasons = {
            s: CONSTANT for s, bad in zip(symbols, np.isnan(np.diag(rho)), strict=True) if bad
        }
        l1 = topology(rho, symbols, reasons).l1
        if l1 is not None:
            found.append(l1)
    return float(np.mean(found)) if found else math.nan


def _null_mean_l1(task: tuple[str, int]) -> float:
    """One permutation: ``"assets"`` shuffles each column in time on its own, ``"dates"``
    shuffles the rows (sessions) jointly. ``task[1]`` seeds the permutation."""
    kind, seed = task
    values: Floats = _SHARED["values"]
    rng = np.random.default_rng(seed)
    if kind == "assets":
        shuffled = np.column_stack([rng.permutation(values[:, j]) for j in range(values.shape[1])])
    else:
        shuffled = values[rng.permutation(len(values))]
    length, step = BASELINE
    return mean_l1(shuffled, _SHARED["symbols"], length, step)


# --------------------------------------------------------------------------- statistics


@dataclass(frozen=True)
class Estimate:
    """A statistic with its 95% interval and the n it was computed from."""

    value: float
    low: float
    high: float
    n: int


def _pearson_rows(a: Floats, b: Floats) -> Floats:
    ac = a - a.mean(axis=-1, keepdims=True)
    bc = b - b.mean(axis=-1, keepdims=True)
    with np.errstate(divide="ignore", invalid="ignore"):
        r: Floats = (ac * bc).sum(axis=-1) / np.sqrt(
            (ac * ac).sum(axis=-1) * (bc * bc).sum(axis=-1)
        )
    return r


def spearman_rows(x: Floats, y: Floats) -> Floats:
    """Spearman's rho of each row pair: Pearson's r of the average ranks; NaN for a constant row."""
    rx: Floats = stats.rankdata(x, axis=-1)
    ry: Floats = stats.rankdata(y, axis=-1)
    return _pearson_rows(rx, ry)


def block_indices(
    n: int, rng: np.random.Generator, block: int, resamples: int
) -> NDArray[np.int64]:
    """Moving-block bootstrap (Kuensch 1989): each resample joins ``ceil(n / block)`` blocks of
    ``block`` consecutive positions with uniform random starts, cut to ``n``."""
    block = max(1, min(block, n))
    count = math.ceil(n / block)
    starts = rng.integers(0, n - block + 1, size=(resamples, count))
    index = (starts[:, :, None] + np.arange(block)[None, None, :]).reshape(resamples, -1)
    return index[:, :n].astype(np.int64)


def interval(samples: Floats, low: float = 2.5, high: float = 97.5) -> tuple[float, float]:
    finite = samples[np.isfinite(samples)]
    if finite.size == 0:
        return math.nan, math.nan
    lo, hi = np.percentile(finite, [low, high])
    return float(lo), float(hi)


def _too_short(n: int, block: int) -> tuple[float, float] | None:
    """No interval (NaN) for a series shorter than two blocks: resampling one or two blocks of
    it says nothing about its uncertainty. The resamples are drawn anyway, so the random
    stream, and every later result, does not depend on it."""
    return (math.nan, math.nan) if n < 2 * block else None


def spearman_estimate(
    x: Floats, y: Floats, rng: np.random.Generator, block: int, resamples: int
) -> Estimate:
    """Spearman's rho of paired series with a moving-block bootstrap 95% interval."""
    n = len(x)
    if n < 3:
        return Estimate(math.nan, math.nan, math.nan, n)
    value = float(spearman_rows(x, y))
    index = block_indices(n, rng, block, resamples)
    lo, hi = _too_short(n, block) or interval(spearman_rows(x[index], y[index]))
    return Estimate(value, lo, hi, n)


def _jaccard_rows(a: NDArray[np.bool_], b: NDArray[np.bool_]) -> Floats:
    both = (a & b).sum(axis=-1).astype(np.float64)
    either = (a | b).sum(axis=-1).astype(np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        r: Floats = np.where(either > 0, both / either, math.nan)
    return r


def jaccard_estimate(
    a: NDArray[np.bool_], b: NDArray[np.bool_], rng: np.random.Generator, block: int, resamples: int
) -> Estimate:
    """|A and B| / |A or B| of two flag series, with a moving-block bootstrap 95% interval."""
    n = len(a)
    if n < 3:
        return Estimate(math.nan, math.nan, math.nan, n)
    value = float(_jaccard_rows(a, b))
    index = block_indices(n, rng, block, resamples)
    lo, hi = _too_short(n, block) or interval(_jaccard_rows(a[index], b[index]))
    return Estimate(value, lo, hi, n)


def permutation_p(observed: float, null: Floats) -> float:
    """Two-sided permutation p-value, ``min(1, 2 * min(upper, lower))`` with
    ``upper = (1 + #{null >= observed}) / (N + 1)`` (Phipson and Smyth 2010), so it is never 0."""
    n = len(null)
    upper = (1 + int(np.sum(null >= observed))) / (n + 1)
    lower = (1 + int(np.sum(null <= observed))) / (n + 1)
    return min(1.0, 2.0 * min(upper, lower))


# --------------------------------------------------------------------------- the four parts


@dataclass(frozen=True)
class SensitivityRow:
    length: int
    step: int
    windows: int
    scored: int
    rho: Estimate  # with the baseline, on shared end dates where both have a score
    flagged: int  # flagged windows of this setting on the shared end dates
    flagged_baseline: int
    jaccard: Estimate


def sensitivity(
    all_series: Mapping[Config, Series], rng: np.random.Generator, block: int, resamples: int
) -> list[SensitivityRow]:
    base = all_series[BASELINE]
    base_at = {d: i for i, d in enumerate(base.ends)}
    rows = []
    for (length, step), s in sorted(all_series.items()):
        shared = [(i, base_at[d]) for i, d in enumerate(s.ends) if d in base_at]
        scored = [
            (i, j) for i, j in shared if s.scores[i] is not None and base.scores[j] is not None
        ]
        x = np.array([s.scores[i] for i, _ in scored], dtype=np.float64)
        y = np.array([base.scores[j] for _, j in scored], dtype=np.float64)
        a = np.array([s.flagged[i] for i, _ in shared], dtype=np.bool_)
        b = np.array([base.flagged[j] for _, j in shared], dtype=np.bool_)
        rows.append(
            SensitivityRow(
                length,
                step,
                len(s.ends),
                sum(v is not None for v in s.scores),
                spearman_estimate(x, y, rng, block, resamples),
                int(a.sum()),
                int(b.sum()),
                jaccard_estimate(a, b, rng, block, resamples),
            )
        )
    return rows


@dataclass(frozen=True, eq=False)
class Bootstrap:
    ends: tuple[date, ...]
    baseline: tuple[float | None, ...]
    low: Floats  # 5th percentile of the resampled scores, per window (NaN when unscored)
    high: Floats  # 95th percentile
    resamples: int
    subset: int
    names: int
    rho: Floats  # Spearman of each resample's scores with the baseline


def bootstrap(
    windows: Sequence[CorrelationWindow],
    base: Series,
    rng: np.random.Generator,
    resamples: int,
    subset: int,
    workers: int,
) -> Bootstrap:
    names = windows[0].symbols
    draws = [tuple(sorted(rng.choice(names, size=subset, replace=False))) for _ in range(resamples)]
    found = run_tasks(
        _subset_scores, [tuple(str(s) for s in d) for d in draws], {"windows": windows}, workers
    )
    matrix = np.array([[math.nan if v is None else v for v in row] for row in found])
    low = np.full(len(windows), math.nan)
    high = np.full(len(windows), math.nan)
    for i in range(len(windows)):
        column = matrix[:, i]
        if np.isfinite(column).any():
            low[i], high[i] = interval(column, 5.0, 95.0)
    scored = np.array([v is not None for v in base.scores])
    baseline = np.array([math.nan if v is None else v for v in base.scores])
    rho = np.array(
        [
            float(spearman_rows(row[scored], baseline[scored])) if scored.sum() >= 3 else math.nan
            for row in matrix
        ]
    )
    return Bootstrap(base.ends, base.scores, low, high, resamples, subset, len(names), rho)


@dataclass(frozen=True)
class EventRow:
    name: str
    start: date
    end: date
    windows: int
    scored: int
    mean: float
    typical: tuple[float, float]  # 2.5-97.5% of the mean of any run of as many scored windows
    percentile: float  # where the event's mean falls among those runs
    peak: float
    peak_end: date | None
    flagged: int


@dataclass(frozen=True, eq=False)
class EventStudy:
    rows: list[EventRow]
    score_forward: Estimate  # Spearman(score, next 20 sessions' realised volatility)
    trailing_forward: Estimate  # Spearman(last 20 sessions' volatility, next 20 sessions')
    score_trailing: Estimate  # Spearman(score, last 20 sessions' volatility)
    ends: tuple[date, ...]  # the windows with a score and 20 sessions after them
    score: Floats
    forward: Floats


def realised(returns: Floats) -> float:
    """Annualised realised volatility: the sample standard deviation times sqrt(252)."""
    return float(np.std(returns, ddof=1) * math.sqrt(SESSIONS_PER_YEAR))


def event_study(
    base: Series, returns: Returns, rng: np.random.Generator, block: int, resamples: int
) -> EventStudy:
    days, values = shared_sessions(returns)
    basket = values.mean(axis=1)  # the equal-weight basket's daily log return
    at = {d: i for i, d in enumerate(days)}
    ends, score, forward, trailing = [], [], [], []
    for d, s in zip(base.ends, base.scores, strict=True):
        k = at.get(d)
        if s is None or k is None or k + HORIZON >= len(days) or k + 1 < HORIZON:
            continue
        ends.append(d)
        score.append(s)
        forward.append(realised(basket[k + 1 : k + 1 + HORIZON]))
        trailing.append(realised(basket[k + 1 - HORIZON : k + 1]))
    x, f, t = (np.array(v, dtype=np.float64) for v in (score, forward, trailing))

    all_scores = np.array([v for v in base.scores if v is not None], dtype=np.float64)
    rows = []
    for name, start, end in EVENTS:
        inside = [i for i, d in enumerate(base.ends) if start <= d <= end]
        values_in = [v for i in inside if (v := base.scores[i]) is not None]
        k = len(values_in)
        mean = float(np.mean(values_in)) if k else math.nan
        if k and len(all_scores) >= k:
            runs = np.convolve(all_scores, np.ones(k) / k, mode="valid")
            typical = interval(runs)
            percentile = float(100.0 * np.mean(runs <= mean))
        else:
            typical, percentile = (math.nan, math.nan), math.nan
        scored_in = [(v, i) for i in inside if (v := base.scores[i]) is not None]
        peak, peak_i = max(scored_in, default=(math.nan, None))
        rows.append(
            EventRow(
                name,
                start,
                end,
                len(inside),
                k,
                mean,
                typical,
                percentile,
                peak,
                None if peak_i is None else base.ends[peak_i],
                sum(base.flagged[i] for i in inside),
            )
        )
    return EventStudy(
        rows,
        spearman_estimate(x, f, rng, block, resamples),
        spearman_estimate(t, f, rng, block, resamples),
        spearman_estimate(x, t, rng, block, resamples),
        tuple(ends),
        x,
        f,
    )


@dataclass(frozen=True, eq=False)
class NullModel:
    name: str
    null: Floats  # the mean L1 of each permutation
    p: float


@dataclass(frozen=True, eq=False)
class NullModels:
    observed: float  # mean L1 of the recomputed 60/5 windows
    windows: int
    sessions: int
    max_difference: float  # largest |recomputed - fetched| correlation over matching windows
    matched: int  # recomputed windows with the same start and end as a fetched one
    models: list[NullModel]


def null_models(
    returns: Returns,
    fetched: Sequence[CorrelationWindow],
    rng: np.random.Generator,
    permutations: int,
    workers: int,
) -> NullModels:
    days, values = shared_sessions(returns)
    length, step = BASELINE
    recomputed = rolling_correlations(values, length, step)
    by_span = {(w.start, w.end): w for w in fetched}
    differences = []
    for i, rho in enumerate(recomputed):
        found = by_span.get((days[i * step], days[i * step + length - 1]))
        if found is None:
            continue
        order = [returns.symbols.index(s) for s in found.symbols]
        mine = rho[np.ix_(order, order)]
        both = np.isfinite(mine) & np.isfinite(found.matrix)
        differences.append(float(np.max(np.abs(mine[both] - found.matrix[both]), initial=0.0)))
    observed = mean_l1(values, returns.symbols, length, step)
    models = []
    for kind, name in (
        ("assets", "each asset shuffled in time"),
        ("dates", "dates shuffled jointly"),
    ):
        seeds = [int(s) for s in rng.integers(0, 2**63 - 1, size=permutations)]
        null = np.array(
            run_tasks(
                _null_mean_l1,
                [(kind, s) for s in seeds],
                {"values": values, "symbols": returns.symbols},
                workers,
            )
        )
        models.append(NullModel(name, null, permutation_p(observed, null)))
    return NullModels(
        observed,
        len(recomputed),
        len(days),
        max(differences, default=math.nan),
        len(differences),
        models,
    )


# --------------------------------------------------------------------------- figures


def _figure(width: float, height: float, rows: int = 1) -> tuple[Figure, list[Axes]]:
    figure = Figure(figsize=(width, height), dpi=150, layout="constrained")
    FigureCanvasAgg(figure)
    axes = [figure.add_subplot(rows, 1, i + 1) for i in range(rows)]
    for ax in axes:
        ax.tick_params(colors=MUTED, labelsize=8)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(GREY)
        ax.grid(axis="y", color="#e6e6e6", linewidth=0.6)
        ax.set_axisbelow(True)
    return figure, axes


def _save(figure: Figure, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(path, facecolor="white", metadata={"Software": None})


def _day(value: date) -> float:
    """A date as Matplotlib's day number (days since its default epoch, 1970-01-01), so every
    axis method takes it; ``xaxis_date`` labels the axis with dates again."""
    return float((value - EPOCH).days)


def _dates(values: Sequence[date]) -> Floats:
    return np.array([_day(d) for d in values], dtype=np.float64)


def plot_sensitivity(rows: Sequence[SensitivityRow], path: Path) -> None:
    others = [r for r in rows if (r.length, r.step) != BASELINE]
    figure, (ax,) = _figure(6.4, 3.4)
    y = np.arange(len(others))
    values = np.array([r.rho.value for r in others])
    # A percentile interval need not contain the point estimate, so draw the two separately
    ax.hlines(y, [r.rho.low for r in others], [r.rho.high for r in others], color=BLUE, linewidth=2)
    ax.plot(values, y, "o", color=BLUE, markersize=5)
    ax.set_yticks(y, [f"{r.length} / {r.step}" for r in others])
    ax.axvline(0.0, color=GREY, linewidth=0.8)
    ax.set_xlim(-1.0, 1.0)
    ax.set_xlabel(
        "Spearman rank correlation with the 60 / 5 score (95% block-bootstrap interval)",
        color=TEXT,
        fontsize=8,
    )
    ax.set_ylabel("window length / step (sessions)", color=TEXT, fontsize=8)
    ax.grid(axis="x", color="#e6e6e6", linewidth=0.6)
    _save(figure, path)


def plot_bootstrap(result: Bootstrap, path: Path) -> None:
    figure, (ax,) = _figure(6.4, 3.0)
    x = _dates(result.ends)
    base = np.array([math.nan if v is None else v for v in result.baseline])
    ax.fill_between(
        x,
        result.low,
        result.high,
        color=BLUE,
        alpha=0.22,
        linewidth=0,
        label=f"5-95% band, {result.resamples} baskets of {result.subset}",
    )
    ax.plot(x, base, color=BLUE, linewidth=1.2, label=f"all {result.names} names (baseline)")
    ax.xaxis_date()
    ax.set_ylim(0, 100)
    ax.set_ylabel("score", color=TEXT, fontsize=8)
    ax.legend(
        frameon=False,
        fontsize=8,
        loc="lower left",
        bbox_to_anchor=(0.0, 1.0),
        ncols=2,
        labelcolor=TEXT,
    )
    _save(figure, path)


def plot_events(result: EventStudy, base: Series, path: Path) -> None:
    figure, (top, bottom) = _figure(6.4, 4.4, rows=2)
    x = _dates(base.ends)
    scored = np.array([math.nan if v is None else v for v in base.scores])
    for ax in (top, bottom):
        for _, start, end in EVENTS:
            ax.axvspan(
                _day(start),
                _day(end),
                color=GREY,
                alpha=0.18,
                linewidth=0,
            )
    top.plot(x, scored, color=BLUE, linewidth=1.1)
    top.set_ylim(0, 100)
    top.set_ylabel("score (60 / 5)", color=TEXT, fontsize=8)
    for name, start, _ in EVENTS:
        top.annotate(
            name,
            (_day(start), 1.0),
            xycoords=top.get_xaxis_transform(),
            fontsize=7,
            color=MUTED,
            va="bottom",
            xytext=(0, 2),
            textcoords="offset points",
        )
    bottom.plot(_dates(result.ends), result.forward * 100.0, color=BLUE, linewidth=1.1)
    bottom.set_ylabel("next 20 sessions'\nvolatility (%, annualised)", color=TEXT, fontsize=8)
    bottom.sharex(top)
    top.xaxis_date()
    bottom.xaxis_date()
    _save(figure, path)


def plot_nulls(result: NullModels, path: Path) -> None:
    figure, axes = _figure(6.4, 3.8, rows=len(result.models))
    for ax, model in zip(axes, result.models, strict=True):
        ax.hist(model.null, bins=30, color=GREY, edgecolor="white", linewidth=0.5)
        ax.axvline(result.observed, color=RED, linewidth=2)
        ax.set_title(
            f"Null: {model.name} (p = {_p(model.p)}, {len(model.null)} permutations)",
            fontsize=8,
            color=TEXT,
            loc="left",
        )
        ax.set_ylabel("permutations", color=TEXT, fontsize=8)
    axes[-1].set_xlabel(
        "mean L1 norm of the H1 landscape over the windows (red: observed)", color=TEXT, fontsize=8
    )
    _save(figure, path)


# --------------------------------------------------------------------------- the report


def _f(value: float, places: int = 2) -> str:
    return "-" if not math.isfinite(value) else f"{value:.{places}f}"


def _ci(e: Estimate, places: int = 2) -> str:
    return f"{_f(e.value, places)} [{_f(e.low, places)}, {_f(e.high, places)}]"


def _p(p: float) -> str:
    return f"{p:.3f}"


def _excludes_zero(e: Estimate) -> bool:
    return math.isfinite(e.low) and (e.low > 0 or e.high < 0)


@dataclass(frozen=True, eq=False)
class Results:
    inputs: Inputs
    rows: list[SensitivityRow]
    boot: Bootstrap
    events: EventStudy
    nulls: NullModels
    base: Series
    block: int
    block_resamples: int
    seconds: float


def conclusion(r: Results) -> list[str]:
    """The honest reading of the numbers, written by rule so it follows the data."""
    others = [row for row in r.rows if (row.length, row.step) != BASELINE]
    rhos = [row.rho.value for row in others if math.isfinite(row.rho.value)]
    jac = [row.jaccard.value for row in others if math.isfinite(row.jaccard.value)]
    lowest = min(others, key=lambda row: row.rho.value if math.isfinite(row.rho.value) else 2.0)
    text = []
    if rhos:
        median = float(np.median(rhos))
        agreement = (
            "is robust to the window length and step"
            if median >= 0.8
            else "depends in part on the window length and step"
            if median >= 0.5
            else "depends strongly on the window length and step"
        )
        flags = (
            f" The flagged transitions agree less (median Jaccard {_f(float(np.median(jac)))}): "
            "which windows are flagged is a property of the settings as much as of the market."
            if jac and float(np.median(jac)) < 0.5
            else f" The flagged transitions overlap with a median Jaccard of "
            f"{_f(float(np.median(jac)))}."
            if jac
            else ""
        )
        text.append(
            f"- **Sensitivity.** The score's ranking of windows {agreement}: across the "
            f"{len(rhos)} other settings its rank correlation with the 60 / 5 "
            f"score runs from {_f(min(rhos))} ({lowest.length} / {lowest.step}) to "
            f"{_f(max(rhos))} (median {_f(median)}).{flags}"
        )
    width = r.boot.high - r.boot.low
    finite = width[np.isfinite(width)]
    if finite.size:
        text.append(
            f"- **Basket.** Leaving out {r.boot.names - r.boot.subset} of the {r.boot.names} names "
            f"moves the score by a median 5-95% band width of {_f(float(np.median(finite)), 1)} "
            f"points (n = {finite.size} windows, {r.boot.resamples} baskets), so a single score "
            "should be read with that band, not to the decimal."
        )
    e = r.events.score_forward
    t = r.events.trailing_forward
    if not math.isfinite(e.value):
        text.append("- **Volatility.** Too few scored windows to relate the score to volatility.")
    elif _excludes_zero(e):
        sign = "higher" if e.value > 0 else "lower"
        independent = r.nulls.models[0] if r.nulls.models else None
        ratio = (
            float(np.mean(independent.null)) / r.nulls.observed
            if independent is not None and r.nulls.observed > 0
            else math.nan
        )
        why = (
            " In stress the names move together: the correlations rise, the distances between "
            "the names shrink and the loops (H1) the L1 norm measures collapse. Null (a), with no "
            f"co-movement, has a mean L1 norm {_f(ratio, 1)} times the observed one. So the "
            "score falls when volatility rises; it does not rise ahead of it."
            if e.value < 0 and ratio > 1
            else ""
        )
        text.append(
            f"- **Volatility.** Higher scores go with {sign} volatility over the next 20 sessions "
            f"(Spearman {_ci(e)}, n = {e.n}), and the interval excludes zero.{why} The last 20 "
            f"sessions' volatility alone ranks the next 20 sessions' at {_ci(t)}: "
            + (
                "clearly better than the score, so the score adds little that a plain volatility "
                "estimate does not already give."
                if math.isfinite(t.low) and t.low > e.high
                else "comparable to the score."
            )
        )
    elif not math.isfinite(e.low):
        text.append(
            f"- **Volatility.** The score's Spearman correlation with the next 20 sessions' "
            f"realised volatility is {_f(e.value)}, but n = {e.n} windows is too few for an "
            "interval, so nothing can be concluded."
        )
    else:
        text.append(
            f"- **Volatility.** No evidence that the score anticipates volatility: its Spearman "
            f"correlation with the next 20 sessions' realised volatility is {_ci(e)} (n = {e.n}), "
            "and the interval includes zero."
        )
    for model in r.nulls.models:
        verdict = "differs from" if model.p < 0.05 else "cannot be told apart from"
        floor = 2.0 / (len(model.null) + 1)
        smallest = (
            f"; with {len(model.null)} permutations no p-value can be smaller"
            if model.p <= floor + 1e-12
            else ""
        )
        text.append(
            f"- **Null ({model.name}).** The observed mean L1 norm {verdict} the null "
            f"(p = {_p(model.p)}, {len(model.null)} permutations of {r.nulls.windows} "
            f"windows{smallest})."
        )
    real = [m.name for m in r.nulls.models if m.p < 0.05]
    structure = (
        "The landscape norms differ from those of shuffled returns ("
        + " and ".join(real)
        + "), so the pipeline picks up structure in the correlations that shuffling destroys."
        if real
        else "The landscape norms cannot be told apart from those of shuffled returns, so this "
        "study finds no structure that the pipeline measures beyond chance."
    )
    edge = (
        _excludes_zero(e)
        and e.value > 0
        and not (math.isfinite(t.low) and math.isfinite(e.high) and t.low > e.high)
    )
    forecast = (
        "The score also ranks future volatility about as well as recent volatility does, which "
        "is some evidence of value as a risk indicator; it is not evidence of a trading edge."
        if edge
        else "This is not evidence that the score forecasts anything: it describes the shape "
        "of the correlations, to be read with its basket band and alongside plain volatility, "
        "not used as a trading signal."
    )
    text.append(
        f"- **Overall.** {structure} {forecast} Gidea and Katz (2018) report that the norms of "
        "persistence landscapes grow in the months before the 2000 and 2008 crashes, on the "
        "daily returns of four US indices; this study uses a different point cloud (correlation "
        f"distances between {r.boot.names} names) and a different period, so it neither "
        "confirms nor refutes their result."
    )
    return text


def render(r: Results, figures: Mapping[str, str]) -> str:
    inputs = r.inputs
    base_windows = inputs.windows[BASELINE]
    names = len(base_windows[0].symbols)
    first, last = base_windows[0].start, base_windows[-1].end
    days, _ = shared_sessions(inputs.returns)
    n = r.nulls
    lines = [
        "# TDA validation study (C16)",
        "",
        f"Generated by `services/risk/studies/tda_validation.py` on "
        f"{datetime.now(UTC):%d %b %Y %H:%M} UTC in {r.seconds / 60:.1f} minutes, from the inputs "
        f"`studies/fetch_validation_inputs.py` fetched from DEV on {inputs.fetched} through the "
        f"API (read-only calls). NumPy {np.__version__}, SciPy {scipy.__version__}, giotto-ph "
        f"{version('giotto-ph')}, Python {platform.python_version()}. Randomness: one generator, "
        f"`numpy.random.default_rng({SEED})`.",
        "",
        "## Method",
        "",
        f"**Data.** {names} names (`contracts/universes/tda-40.json`), daily adjusted log returns "
        f"from {days[0]} to {days[-1]} (the 60 / 5 windows run from {first} to {last}). The "
        "rolling correlation windows come from the market service's "
        "correlation API (C4) exactly as an analysis reads them, for every window length in "
        f"{{{', '.join(map(str, LENGTHS))}}} and step in {{{', '.join(map(str, STEPS))}}} "
        "sessions. "
        "The data is vendor-derived and is not in the repository.",
        "",
        "**Pipeline.** Each window goes through the risk service's own code (`qs_risk.domain.tda`, "
        "ADR 07): the correlation distance sqrt(2(1 - rho)), Vietoris-Rips persistence, the first "
        "five landscapes of H1 on 200 grid points (Bubenik 2015), their L1 norm, the score "
        "100 / (1 + exp(-z)) of the norm against the trailing 252 sessions, and the transition "
        "flag (a landscape distance above the mean plus two standard deviations of the 52 before "
        "it). The method follows Gidea and Katz (2018), who track landscape norms of sliding "
        "windows of returns ahead of crashes.",
        "",
        f"**Uncertainty (C-NFR-14).** Statistics over consecutive windows are autocorrelated "
        f"(windows overlap), so their 95% intervals come from a moving-block bootstrap (Kuensch "
        f"1989) with blocks of {r.block} and {r.block_resamples:,} resamples. Permutation p-values "
        "count the observed value as one of the permutations (Phipson and Smyth 2010). Every "
        "estimate below gives its interval and n.",
        "",
        "## 1. Sensitivity to the window length and step",
        "",
        "The score series of each setting is compared with the 60 / 5 baseline on the window end "
        "dates both have. rho: Spearman rank correlation of the scores where both are scored. "
        "Jaccard: overlap of the flagged windows on the shared end dates (flagged in both / "
        "flagged in either). At step 1 the transition rule's 52 earlier distances span 52 "
        "sessions rather than 260, so its flags are not expected to match. A setting with the "
        "baseline's length of 60 has the very same correlation matrix at every shared end date, so "
        "its score differs only through the trailing windows it is compared with; another length "
        "changes the matrices themselves.",
        "",
        "| Length / step | Windows | Scored | Shared, scored (n) | rho [95% CI] "
        "| Flagged (this / baseline) | Shared dates (n) | Jaccard [95% CI] |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in r.rows:
        label = (
            f"**{row.length} / {row.step}** (baseline)"
            if (row.length, row.step) == BASELINE
            else f"{row.length} / {row.step}"
        )
        lines.append(
            f"| {label} | {row.windows} | {row.scored} | {row.rho.n} | {_ci(row.rho)} "
            f"| {row.flagged} / {row.flagged_baseline} | {row.jaccard.n} | {_ci(row.jaccard)} |"
        )
    width = r.boot.high - r.boot.low
    finite = np.isfinite(width)
    base = np.array([math.nan if v is None else v for v in r.boot.baseline])
    inside = finite & (base >= r.boot.low) & (base <= r.boot.high)
    rho_lo, rho_hi = interval(r.boot.rho, 5.0, 95.0)
    good_rho = r.boot.rho[np.isfinite(r.boot.rho)]
    median_rho = float(np.median(good_rho)) if good_rho.size else math.nan
    windows_n = int(finite.sum())
    median_width = float(np.median(width[finite])) if windows_n else math.nan
    width_lo, width_hi = interval(width[finite], 5.0, 95.0)
    share_inside = 100.0 * inside.sum() / windows_n if windows_n else math.nan
    boot_title = f"{r.boot.resamples} baskets of {r.boot.subset} of {r.boot.names}"
    ev = r.events
    h = HORIZON
    pairs = (
        (f"score vs next {h} sessions' volatility", ev.score_forward),
        (f"last {h} sessions' volatility vs next {h} (reference)", ev.trailing_forward),
        (f"score vs last {h} sessions' volatility", ev.score_trailing),
    )
    lines += [
        "",
        f"![Rank correlation of each setting's score with the baseline]({figures['sensitivity']})",
        "",
        f"## 2. Bootstrap over the basket ({boot_title})",
        "",
        f"Each resample draws {r.boot.subset} of the {r.boot.names} names without replacement and "
        "scores the matching sub-matrices of the saved 60 / 5 windows; nothing is fetched again. "
        "The band is the 5th to 95th percentile of the resampled scores of each window.",
        "",
        "| Measure | Value | n |",
        "|---|---|---|",
        f"| Median band width (score points) | {_f(median_width, 1)} (5-95% of windows: "
        f"{_f(width_lo, 1)} to {_f(width_hi, 1)}) | {windows_n} windows |",
        f"| Baseline inside its band | {_f(share_inside, 1)}% of windows | {windows_n} windows |",
        f"| Spearman of a resample's scores with the baseline | median {_f(median_rho)} "
        f"(5-95%: {_f(rho_lo)} to {_f(rho_hi)}) | {r.boot.resamples} baskets |",
        "",
        f"![The 60 / 5 score with the 5-95% band of the basket bootstrap]({figures['bootstrap']})",
        "",
        "## 3. Event study",
        "",
        "The score in four stress periods. Mean: the mean score of the windows ending in the "
        "period. Typical range: the 2.5 to 97.5% range of the mean of every run of as many "
        "consecutive scored windows in the whole sample, with the percentile of the event's "
        "mean among them. The first year of data has no score (252 trailing sessions are "
        "needed), so Aug 2015 cannot be scored.",
        "",
        "| Period | Windows | Scored (n) | Mean score | Typical range | Percentile "
        "| Peak (window end) | Flagged |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for e in r.events.rows:
        peak = f"{_f(e.peak, 1)} ({e.peak_end})" if e.peak_end else "-"
        lines.append(
            f"| {e.name} | {e.windows} | {e.scored} | {_f(e.mean, 1)} | {_f(e.typical[0], 1)} to "
            f"{_f(e.typical[1], 1)} | {_f(e.percentile, 0)} | {peak} | {e.flagged} |"
        )
    lines += [
        "",
        f"Volatility: the annualised realised volatility of the equal-weight basket (mean of the "
        f"{names} names' daily log returns, on the sessions all share) over the {HORIZON} sessions "
        "after each window ends, against the window's score. Spearman rho with a moving-block "
        "bootstrap 95% interval:",
        "",
        "| Pair | rho [95% CI] | n |",
        "|---|---|---|",
        *(f"| {label} | {_ci(e)} | {e.n} |" for label, e in pairs),
        "",
        f"![The score and the next {h} sessions' volatility, stress periods shaded]"
        f"({figures['events']})",
        "",
        "## 4. Null models",
        "",
        f"The returns are aligned on the {n.sessions} sessions all {names} names share, and the "
        "60 / 5 rolling Pearson correlations are recomputed by C4's rule "
        "(`services/market/src/qs_market/correlation.py`: inner join on sessions, clamped and "
        f"rounded to 8 decimals). Check of the recomputation: over the {n.matched} windows with "
        f"the same dates as the fetched ones, the largest difference from C4's correlations is "
        f"{n.max_difference:.1e}. Statistic: the mean L1 norm over the {n.windows} windows. Null "
        "(a) shuffles each name's returns in time on its own (no co-movement left); null (b) "
        "shuffles the dates jointly (the same cross-section each day, no time order).",
        "",
        "| Null | Observed mean L1 | Null mean | Null 2.5-97.5% | p (two-sided) "
        "| Permutations | Windows |",
        "|---|---|---|---|---|---|---|",
    ]
    for model in n.models:
        lo, hi = interval(model.null)
        lines.append(
            f"| {model.name} | {n.observed:.4g} | {float(np.mean(model.null)):.4g} | {lo:.4g} to "
            f"{hi:.4g} | {_p(model.p)} | {len(model.null)} | {n.windows} |"
        )
    lines += [
        "",
        f"![The mean L1 norm under each null, with the observed value]({figures['nulls']})",
        "",
        "## Conclusion",
        "",
        *conclusion(r),
        "",
        "## References",
        "",
        '- M. Gidea and Y. Katz, "Topological data analysis of financial time series: Landscapes '
        'of crashes", *Physica A* 491 (2018) 820-834.',
        '- P. Bubenik, "Statistical topological data analysis using persistence landscapes", '
        "*Journal of Machine Learning Research* 16 (2015) 77-102.",
        '- H. R. Kuensch, "The jackknife and the bootstrap for general stationary observations", '
        "*Annals of Statistics* 17 (1989) 1217-1241.",
        '- B. Phipson and G. K. Smyth, "Permutation p-values should never be zero", *Statistical '
        "Applications in Genetics and Molecular Biology* 9 (2010) article 39.",
        "",
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------- main


def study(
    inputs: Inputs,
    *,
    resamples: int,
    subset: int,
    permutations: int,
    block: int,
    block_resamples: int,
    workers: int,
) -> Results:
    began = time.perf_counter()
    rng = np.random.default_rng(SEED)
    configs = sorted(inputs.windows)
    found = run_tasks(_config_series, configs, {"windows": inputs.windows}, workers)
    all_series = dict(zip(configs, found, strict=True))
    base = all_series[BASELINE]
    rows = sensitivity(all_series, rng, block, block_resamples)
    boot = bootstrap(inputs.windows[BASELINE], base, rng, resamples, subset, workers)
    events = event_study(base, inputs.returns, rng, block, block_resamples)
    nulls = null_models(inputs.returns, inputs.windows[BASELINE], rng, permutations, workers)
    return Results(
        inputs, rows, boot, events, nulls, base, block, block_resamples, time.perf_counter() - began
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--data", type=Path, default=DATA, help="the fetched inputs")
    parser.add_argument("--report", type=Path, default=REPORT, help="the Markdown report")
    parser.add_argument("--figures", type=Path, default=FIGURES, help="the folder for the figures")
    parser.add_argument("--resamples", type=int, default=RESAMPLES)
    parser.add_argument("--subset", type=int, default=SUBSET)
    parser.add_argument("--permutations", type=int, default=PERMUTATIONS)
    parser.add_argument("--block-resamples", type=int, default=BLOCK_RESAMPLES)
    parser.add_argument("--workers", type=int, default=1, help="processes; the result is the same")
    args = parser.parse_args(argv)
    if args.subset < MIN_ASSETS:
        parser.error(f"--subset must be at least {MIN_ASSETS}")

    results = study(
        load_inputs(args.data),
        resamples=args.resamples,
        subset=args.subset,
        permutations=args.permutations,
        block=BLOCK,
        block_resamples=args.block_resamples,
        workers=args.workers,
    )
    names = {
        "sensitivity": "tda-sensitivity.png",
        "bootstrap": "tda-bootstrap.png",
        "events": "tda-events.png",
        "nulls": "tda-null-models.png",
    }
    plot_sensitivity(results.rows, args.figures / names["sensitivity"])
    plot_bootstrap(results.boot, args.figures / names["bootstrap"])
    plot_events(results.events, results.base, args.figures / names["events"])
    plot_nulls(results.nulls, args.figures / names["nulls"])
    relative = Path(os.path.relpath(args.figures, args.report.parent))
    links = {k: (relative / v).as_posix() for k, v in names.items()}
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(render(results, links), encoding="utf-8", newline="\n")
    print(f"report written to {args.report.name} in {results.seconds / 60:.1f} minutes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
