"""The topological risk score of each window, from 0 to 100 (ADR 07 D6, C-FR-13).

The score compares a window's landscape L1 norm with the windows of the year before it, as
in M. Gidea and Y. Katz, "Topological data analysis of financial time series: landscapes of
crashes", Physica A 491 (2018) 820-834, where a rise in the norms precedes a crash.
"""

import math
from dataclasses import dataclass

import numpy as np

SESSIONS = 252
"""The trailing period, in sessions (one trading year)."""

MIN_TRAILING = 30
"""The fewest non-skipped earlier windows a score needs, unless the period has fewer windows."""

INSUFFICIENT_HISTORY = "insufficient history"
NO_VARIATION = "no variation in the trailing windows"
SMALLEST_SD = 1e-12
Z_LIMIT = 50.0


@dataclass(frozen=True)
class Score:
    """A score in [0, 100], or ``None`` with the reason there is none."""

    value: float | None
    reason: str | None


def scores(l1: list[float | None], step: int, skipped: list[str | None]) -> list[Score]:
    """The score of every window, in order.

    The trailing period of window i is the ``M = ceil(252 / step)`` windows before it, so it
    covers 252 sessions. Using the L1 norms of the non-skipped windows among them:

    ``z = (L1_i - mean) / sd`` with the sample standard deviation (``ddof=1``), clipped to
    [-50, 50], and ``score = 100 / (1 + exp(-z))``. A score of 50 is an average window; a
    score near 100 is far above the year before.

    The score is ``None`` with a reason when the window was skipped (its skipped reason), when
    fewer than M earlier windows exist or fewer than ``min(30, M)`` of them are non-skipped
    (``"insufficient history"``), or when the standard deviation is below 1e-12 (``"no
    variation in the trailing windows"``). A standard deviation needs two values, so fewer than
    two non-skipped earlier windows is also ``"insufficient history"``; this matters only when
    ``step >= 252``, where M is 1.

    Reference: Gidea, M. and Katz, Y. (2018), "Topological data analysis of financial time
    series: landscapes of crashes", Physica A 491, 820-834 (the L1 norm as the signal);
    Lane C guide §7.7 (the z-score and logistic map).
    """
    _check(l1, step, skipped)
    trailing, needed = _trailing(step)
    return [_score(l1, skipped, i, trailing, needed) for i in range(len(l1))]


def score_at(l1: list[float | None], step: int, skipped: list[str | None], i: int) -> Score:
    """The score of window ``i`` alone, by the rule of :func:`scores`: the same value, without
    scoring every earlier window again. It reads only windows ``i - M`` to ``i``.

    ``score_i = 100 / (1 + exp(-z_i))`` with ``z_i = (L1_i - mean) / sd`` over the trailing
    M windows.

    Reference: Gidea and Katz (2018), Physica A 491, 820-834; Lane C guide §7.7.
    """
    _check(l1, step, skipped)
    if not 0 <= i < len(l1):
        raise IndexError(f"window {i} is not in the {len(l1)} windows given")
    trailing, needed = _trailing(step)
    return _score(l1, skipped, i, trailing, needed)


def _check(l1: list[float | None], step: int, skipped: list[str | None]) -> None:
    if step < 1:
        raise ValueError("step must be at least 1")
    if len(l1) != len(skipped):
        raise ValueError("l1 and skipped must have one entry per window")
    for value, reason in zip(l1, skipped, strict=True):
        if reason is None and (value is None or not math.isfinite(value)):
            raise ValueError("a window that is not skipped needs a finite L1 norm")


def _trailing(step: int) -> tuple[int, int]:
    """M, the windows in the trailing period, and how many non-skipped ones a score needs."""
    trailing_windows = math.ceil(SESSIONS / step)
    return trailing_windows, max(2, min(MIN_TRAILING, trailing_windows))


def _score(
    l1: list[float | None], skipped: list[str | None], i: int, trailing: int, needed: int
) -> Score:
    reason = skipped[i]
    if reason is not None:
        return Score(None, reason)
    if i < trailing:
        return Score(None, INSUFFICIENT_HISTORY)
    earlier = [l1[j] for j in range(i - trailing, i) if skipped[j] is None]
    if len(earlier) < needed:
        return Score(None, INSUFFICIENT_HISTORY)
    history = np.array(earlier, dtype=np.float64)
    sd = float(np.std(history, ddof=1))
    if sd < SMALLEST_SD:
        return Score(None, NO_VARIATION)
    value = l1[i]
    assert value is not None  # checked for every window that is not skipped
    z = min(Z_LIMIT, max(-Z_LIMIT, (value - float(np.mean(history))) / sd))
    return Score(100.0 / (1.0 + math.exp(-z)), None)
