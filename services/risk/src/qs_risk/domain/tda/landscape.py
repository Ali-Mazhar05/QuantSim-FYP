"""Persistence landscapes, their norms and the distance between them (ADR 07 D5 and D7, C-FR-10).

Reference: P. Bubenik, "Statistical topological data analysis using persistence landscapes",
Journal of Machine Learning Research 16 (2015) 77-102.
"""

import math

import numpy as np
from numpy.typing import NDArray

LEVELS = 5
"""The landscape functions lambda_1 to lambda_5 kept for every window."""


def landscapes(
    h1: NDArray[np.float64], grid: NDArray[np.float64], k: int = LEVELS
) -> NDArray[np.float64]:
    """The first ``k`` landscape functions on ``grid``, as an array of shape (k, len(grid)).

    ``lambda_j(t) = j-th largest of max(0, min(t - b, d - t))`` over the pairs ``(b, d)``,
    and 0 when there are fewer than j pairs (Bubenik 2015, definition 3).

    Reference: Bubenik, P. (2015), "Statistical topological data analysis using persistence
    landscapes", J. Machine Learning Research 16, 77-102.
    """
    if k < 1:
        raise ValueError("k must be at least 1")
    pairs = np.asarray(h1, dtype=np.float64).reshape(-1, 2)
    t = np.asarray(grid, dtype=np.float64)
    levels = np.zeros((k, t.size), dtype=np.float64)
    if pairs.shape[0] == 0:
        return levels
    tents = np.maximum(
        0.0, np.minimum(t[None, :] - pairs[:, 0][:, None], pairs[:, 1][:, None] - t[None, :])
    )
    ranked = -np.sort(-tents, axis=0)
    top = min(k, ranked.shape[0])
    levels[:top] = ranked[:top]
    return levels


def norms(levels: NDArray[np.float64], grid: NDArray[np.float64]) -> tuple[float, float]:
    """The L1 and L2 norms of a landscape, by the trapezoid rule on ``grid``.

    ``L1 = sum_j integral lambda_j(t) dt`` and ``L2 = sqrt(sum_j integral lambda_j(t)^2 dt)``
    (Bubenik 2015, section 2.4).

    Reference: Bubenik, P. (2015), J. Machine Learning Research 16, 77-102.
    """
    values = np.asarray(levels, dtype=np.float64)
    t = np.asarray(grid, dtype=np.float64)
    l1 = float(np.sum(np.trapezoid(values, t, axis=1)))
    l2 = math.sqrt(float(np.sum(np.trapezoid(values**2, t, axis=1))))
    return l1, l2


def landscape_distance(
    a: NDArray[np.float64], b: NDArray[np.float64], grid: NDArray[np.float64]
) -> float:
    """The L2 distance between two landscapes, by the trapezoid rule on ``grid``.

    ``d(a, b) = ||a - b||_2 = sqrt(sum_j integral (a_j(t) - b_j(t))^2 dt)``.

    Reference: Bubenik, P. (2015), J. Machine Learning Research 16, 77-102 (the L^p
    landscape distance); Gidea, M. and Katz, Y. (2018), "Topological data analysis of
    financial time series: landscapes of crashes", Physica A 491, 820-834.
    """
    first = np.asarray(a, dtype=np.float64)
    second = np.asarray(b, dtype=np.float64)
    if first.shape != second.shape:
        raise ValueError("the landscapes must have the same shape")
    t = np.asarray(grid, dtype=np.float64)
    return math.sqrt(float(np.sum(np.trapezoid((first - second) ** 2, t, axis=1))))
