"""Results at a chosen filtration scale ε (ADR 07 D11, C-FR-24).

The user picks one scale ε for a whole analysis. Persistent homology is then that of the
Vietoris-Rips filtration stopped at ε (Ripser's ``thresh``), which is the stored diagram cut at
ε: a pair born after ε is gone, and a pair still alive at ε never dies, its death taken as ε, the
largest filtration value. Everything after the homology is the stored pipeline (D5 to D7)
applied to the cut diagrams: the landscape and its norms, the complexity score, the landscape
distance and its flag, and the regime-shift score, which z-scores that distance against the
trailing year. At ε = 2 nothing is cut, because every correlation distance is at most 2, so the
results equal the stored rows.

Nothing here is stored: it is computed on read from the stored H1 diagrams.
"""

import statistics
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from qs_risk.domain.tda.filtration import SCALE_MAX
from qs_risk.domain.tda.landscape import landscape_distance, landscapes, norms
from qs_risk.domain.tda.score import Score, scores
from qs_risk.domain.tda.transition import Transition, transitions

FIRST_WINDOW = "no window before it"
PREVIOUS_SKIPPED = "the window before was skipped"


def cut(h1: NDArray[np.float64], scale: float) -> NDArray[np.float64]:
    """The H1 pairs of the Rips filtration stopped at ``scale``, as an array of shape (k, 2).

    ``cut(Dgm, ε) = {(b, min(d, ε)) : (b, d) in Dgm, b <= ε}``: a loop born after ε never
    appears, and one alive at ε never dies in the stopped filtration; its death is taken as ε,
    the largest filtration value, so its landscape tent closes at ε.

    Raises ``ValueError`` for a scale outside [0, 2].

    Reference: Bauer, U. (2021), "Ripser: efficient computation of Vietoris-Rips persistence
    barcodes", J. Applied and Computational Topology 5, 391-423 (the threshold); Edelsbrunner,
    H. and Harer, J. (2010), Computational Topology, AMS, ch. VII (persistence of a filtration
    and of its truncation).
    """
    if not 0.0 <= scale <= SCALE_MAX:
        raise ValueError(f"the scale must lie in [0, {SCALE_MAX}]")
    pairs = np.asarray(h1, dtype=np.float64).reshape(-1, 2)
    kept = pairs[pairs[:, 0] <= scale]
    return np.column_stack([kept[:, 0], np.minimum(kept[:, 1], scale)])


def _persistence(pairs: NDArray[np.float64]) -> float:
    """Total persistence of a diagram, ``sum(d - b)`` over its pairs."""
    return float(np.sum(pairs[:, 1] - pairs[:, 0])) if pairs.shape[0] else 0.0


def default_scale(diagrams: Sequence[NDArray[np.float64] | None]) -> float:
    """An analysis's default scale: the median birth of each window's most persistent loop.

    ``ε_default = median_i b_i`` over the analysed windows i with at least one H1 pair, where
    ``(b_i, d_i)`` is the pair of window i with the largest ``d - b`` (the first on a tie);
    2.0 when no window has a pair. ``None`` entries (skipped windows) are left out.

    The rule looks ahead: a window's default is set partly by later windows, so the study also
    reports every result at ε = 2 (ADR 07 D11).

    Reference: ADR 07 D11 (pre-registered 2026-12-08); Lane C guide §7.7.
    """
    births: list[float] = []
    for h1 in diagrams:
        if h1 is None:
            continue
        pairs = np.asarray(h1, dtype=np.float64).reshape(-1, 2)
        if pairs.shape[0] == 0:
            continue
        births.append(float(pairs[int(np.argmax(pairs[:, 1] - pairs[:, 0])), 0]))
    return float(statistics.median(births)) if births else SCALE_MAX


@dataclass(frozen=True)
class WindowAtScale:
    """One window's results at the scale: ``levels`` is ``None`` for a skipped window, and
    ``transition`` is ``None`` when the window or the one before it was skipped. ``loops`` is the
    number of H1 pairs born by the scale and ``persistence`` their total persistence in the cut
    diagram, ``sum(min(d, ε) - b)``; both are ``None`` for a skipped window."""

    levels: NDArray[np.float64] | None
    loops: int | None
    persistence: float | None
    l1: float | None
    l2: float | None
    complexity: Score
    transition: Transition | None
    shift: Score


def at_scale(
    diagrams: Sequence[NDArray[np.float64] | None],
    skipped: Sequence[str | None],
    step: int,
    scale: float,
    grid: NDArray[np.float64],
) -> list[WindowAtScale]:
    """Every window's landscape, norms, complexity score, transition and regime-shift score at
    ``scale``, from the H1 diagrams of the windows in order (``None`` for a skipped one).

    With ``Λ_i = landscapes(cut(Dgm_i, ε))`` (D5): ``complexity = scores(L1(Λ), step)`` (D6);
    ``d_i = ||Λ_i - Λ_(i-1)||_2`` when windows i and i - 1 were both analysed, and the flag of
    ``transitions(d)`` (D7); ``shift = scores(d, step)``, the D6 rule applied to the distances,
    where a window without a distance counts as skipped. The H1 structure behind the distance
    is reported too: ``loops_i = |cut(Dgm_i, ε)|`` and ``persistence_i = sum(min(d, ε) - b)``.

    Reference: ADR 07 D5 to D7 and D11; Gidea, M. and Katz, Y. (2018), "Topological data
    analysis of financial time series: landscapes of crashes", Physica A 491, 820-834.
    """
    if len(diagrams) != len(skipped):
        raise ValueError("diagrams and skipped must have one entry per window")
    for h1, reason in zip(diagrams, skipped, strict=True):
        if (h1 is None) != (reason is not None):
            raise ValueError("a window has a diagram exactly when it was not skipped")
    t = np.asarray(grid, dtype=np.float64)
    cuts = [None if h1 is None else cut(h1, scale) for h1 in diagrams]
    levels: list[NDArray[np.float64] | None] = [
        None if c is None else landscapes(c, t) for c in cuts
    ]
    loops: list[int | None] = [None if c is None else int(c.shape[0]) for c in cuts]
    persistences: list[float | None] = [None if c is None else _persistence(c) for c in cuts]
    pairs = [None if lv is None else norms(lv, t) for lv in levels]
    l1s: list[float | None] = [None if p is None else p[0] for p in pairs]
    l2s: list[float | None] = [None if p is None else p[1] for p in pairs]
    complexity = scores(l1s, step, list(skipped))

    distances: list[float | None] = []
    missing: list[str | None] = []
    for i, current in enumerate(levels):
        before = levels[i - 1] if i > 0 else None
        if current is None:
            distances.append(None)
            missing.append(skipped[i])
        elif before is None:
            distances.append(None)
            missing.append(FIRST_WINDOW if i == 0 else PREVIOUS_SKIPPED)
        else:
            distances.append(landscape_distance(before, current, t))
            missing.append(None)
    flags = transitions(distances)
    shift = scores(distances, step, missing)

    return [
        WindowAtScale(
            levels=levels[i],
            loops=loops[i],
            persistence=persistences[i],
            l1=l1s[i],
            l2=l2s[i],
            complexity=complexity[i],
            transition=flags[i],
            shift=shift[i],
        )
        for i in range(len(diagrams))
    ]
