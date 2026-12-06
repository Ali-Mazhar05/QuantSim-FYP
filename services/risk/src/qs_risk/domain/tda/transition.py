"""Regime transitions: a landscape that moved unusually far from the window before
(ADR 07 D7, C-FR-14).

The distance between consecutive landscapes is ``landscape.landscape_distance``. A window is
flagged when that distance is more than two standard deviations above the mean of the 52
distances before it, the rule of C-FR-14. Reference for using landscape distances to detect
changes in market structure: M. Gidea and Y. Katz, "Topological data analysis of financial
time series: landscapes of crashes", Physica A 491 (2018) 820-834.
"""

from dataclasses import dataclass

import numpy as np

LOOKBACK = 52
"""The earlier distances the threshold is computed from."""


@dataclass(frozen=True)
class Transition:
    """One window's landscape distance from the window before, and whether it is flagged.

    ``threshold`` is ``None`` (and the window is never flagged) until 52 earlier distances
    exist.
    """

    distance: float
    threshold: float | None
    flagged: bool


def transitions(distances: list[float | None], lookback: int = LOOKBACK) -> list[Transition | None]:
    """The transition of every window, in order.

    Entry i is ``None`` when ``distances[i]`` is ``None`` (the window or the one before it was
    skipped). Otherwise the threshold is ``mean + 2 * sd`` of the previous ``lookback``
    non-``None`` distances, with the sample standard deviation (``ddof=1``), and the window is
    flagged when its distance is above the threshold. A window is never compared with a
    threshold it helped to set.

    ``threshold_i = mean(d) + 2 * sd(d)`` over the previous ``lookback`` distances;
    ``flagged_i = d_i > threshold_i``.

    Reference: Gidea, M. and Katz, Y. (2018), "Topological data analysis of financial time
    series: landscapes of crashes", Physica A 491, 820-834; Lane C guide §7.7.
    """
    if lookback < 2:
        raise ValueError("lookback must be at least 2")
    earlier: list[float] = []
    result: list[Transition | None] = []
    for distance in distances:
        if distance is None:
            result.append(None)
            continue
        if len(earlier) < lookback:
            result.append(Transition(distance, None, False))
        else:
            window = np.array(earlier[-lookback:], dtype=np.float64)
            threshold = float(np.mean(window) + 2.0 * np.std(window, ddof=1))
            result.append(Transition(distance, threshold, distance > threshold))
        earlier.append(distance)
    return result
