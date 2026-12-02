"""Generated correlation windows, and every TDA stage run over them in order, as the job will
(shared by the determinism and timing tests)."""

from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from numpy.typing import NDArray

from qs_risk.domain.tda import GRID
from qs_risk.domain.tda.betti import betti_curve
from qs_risk.domain.tda.distance import clean_window, correlation_distance
from qs_risk.domain.tda.landscape import landscape_distance, landscapes, norms
from qs_risk.domain.tda.persistence import rips_diagrams
from qs_risk.domain.tda.score import Score, scores
from qs_risk.domain.tda.transition import Transition, transitions


def correlation_windows(
    n_windows: int, n_assets: int, seed: int, length: int = 60
) -> list[list[list[float | None]]]:
    """Valid correlation matrices of one-factor returns, as the cells the market service sends."""
    rng = np.random.default_rng(seed)
    windows: list[list[list[float | None]]] = []
    for _ in range(n_windows):
        loading = rng.uniform(0.2, 0.9, n_assets)
        market = rng.standard_normal(length)
        returns = loading[:, None] * market[None, :] + rng.standard_normal((n_assets, length))
        rho = np.clip(np.atleast_2d(np.corrcoef(returns)), -1.0, 1.0)
        windows.append([[float(v) for v in row] for row in rho])
    return windows


@dataclass(frozen=True, eq=False)
class WindowResult:
    distance: NDArray[np.float64]
    h0: NDArray[np.float64]
    h1: NDArray[np.float64]
    beta0: NDArray[np.int64]
    beta1: NDArray[np.int64]
    levels: NDArray[np.float64]
    l1: float
    l2: float


def run(
    windows: list[list[list[float | None]]], step: int = 5
) -> tuple[list[WindowResult], list[Score], list[Transition | None]]:
    """Every stage, window by window, then the scores and the transitions."""
    symbols = [f"S{i + 1:02d}" for i in range(len(windows[0]))]
    results: list[WindowResult] = []
    for matrix in windows:
        clean = clean_window(matrix, symbols, {})
        distance = correlation_distance(clean.rho)
        diagrams = rips_diagrams(distance)
        levels = landscapes(diagrams.h1, GRID)
        l1, l2 = norms(levels, GRID)
        results.append(
            WindowResult(
                distance,
                diagrams.h0,
                diagrams.h1,
                betti_curve(diagrams.h0, GRID, essential=1),
                betti_curve(diagrams.h1, GRID),
                levels,
                l1,
                l2,
            )
        )
    window_scores = scores([r.l1 for r in results], step, [None] * len(results))
    distances: list[float | None] = [None] + [
        landscape_distance(a.levels, b.levels, GRID) for a, b in pairwise(results)
    ]
    return results, window_scores, transitions(distances)
