"""Results at a chosen filtration scale ε (ADR 07 D11, C-FR-24)."""

import math

import numpy as np
import pytest
from gph import ripser_parallel
from hypothesis import given, settings
from hypothesis import strategies as st

from qs_risk.domain.tda import GRID
from qs_risk.domain.tda.landscape import landscape_distance, landscapes, norms
from qs_risk.domain.tda.persistence import rips_diagrams
from qs_risk.domain.tda.scale import (
    FIRST_WINDOW,
    PREVIOUS_SKIPPED,
    at_scale,
    cut,
    default_scale,
)
from qs_risk.domain.tda.score import INSUFFICIENT_HISTORY, NO_VARIATION, scores
from qs_risk.domain.tda.transition import transitions

coordinates = st.floats(-0.6, 0.6, allow_nan=False)
clouds = st.lists(st.tuples(coordinates, coordinates), min_size=4, max_size=12, unique=True)


def euclidean(points: list[tuple[float, float]]) -> np.ndarray:
    p = np.asarray(points, dtype=np.float64)
    return np.sqrt(((p[:, None, :] - p[None, :, :]) ** 2).sum(-1))


def h1(*pairs: tuple[float, float]) -> np.ndarray:
    return np.asarray(pairs, dtype=np.float64).reshape(-1, 2)


def test_a_cut_drops_late_loops_and_closes_live_ones_at_the_scale() -> None:
    dgm = h1((0.5, 0.7), (0.9, 1.4), (1.2, 1.3))
    assert cut(dgm, 1.0).tolist() == [[0.5, 0.7], [0.9, 1.0]]
    assert cut(dgm, 0.4).shape == (0, 2)
    assert cut(dgm, 2.0).tolist() == dgm.tolist()


@pytest.mark.parametrize("scale", [-0.01, 2.01, math.nan])
def test_a_scale_outside_0_to_2_is_refused(scale: float) -> None:
    with pytest.raises(ValueError, match="scale"):
        cut(h1((0.5, 0.7)), scale)


@settings(max_examples=150, deadline=None)
@given(clouds, st.floats(0.0, 2.0, allow_nan=False))
def test_the_cut_diagram_is_ripsers_diagram_with_the_threshold(
    points: list[tuple[float, float]], scale: float
) -> None:
    distance = euclidean(points)
    full = rips_diagrams(distance).h1
    # pairs within a float32 step of the scale are tied differently by the threshold: skip them
    if any(min(abs(scale - b), abs(scale - d)) < 1e-6 for b, d in full.tolist()):
        return
    stopped = ripser_parallel(distance, metric="precomputed", maxdim=1, n_threads=1, thresh=scale)
    expected = np.asarray(stopped["dgms"][1], dtype=np.float64).reshape(-1, 2)
    expected = expected[expected[:, 1] > expected[:, 0]]
    expected[:, 1] = np.minimum(expected[:, 1], scale)  # a loop alive at the scale never dies
    got = cut(full, scale)
    assert sorted(map(tuple, got.tolist())) == pytest.approx(sorted(map(tuple, expected.tolist())))


def test_the_default_is_the_median_birth_of_each_windows_most_persistent_loop() -> None:
    diagrams = [
        h1((1.0, 1.1), (1.2, 1.5)),  # most persistent: born at 1.2
        None,  # skipped
        h1(),  # no loop
        h1((0.8, 1.0)),  # born at 0.8
        h1((1.1, 1.2), (1.3, 1.4)),  # tie: the first, born at 1.1
    ]
    assert default_scale(diagrams) == pytest.approx(1.1)
    assert default_scale([None, h1()]) == 2.0


def series(n: int, seed: int) -> list[np.ndarray]:
    """Diagrams of n windows from random point clouds, scaled into [0, 2]."""
    rng = np.random.default_rng(seed)
    return [rips_diagrams(euclidean(rng.uniform(-0.5, 0.5, (9, 2)).tolist())).h1 for _ in range(n)]


def test_at_2_the_results_are_the_stored_pipelines() -> None:
    diagrams: list[np.ndarray | None] = list(series(70, 1))
    diagrams[30] = None
    skipped = [None if d is not None else "fewer than 8 assets" for d in diagrams]
    got = at_scale(diagrams, skipped, step=5, scale=2.0, grid=GRID)

    levels = [None if d is None else landscapes(d, GRID) for d in diagrams]
    l1 = [None if lv is None else norms(lv, GRID)[0] for lv in levels]
    expected_scores = scores(l1, 5, skipped)
    distances = [
        None
        if i == 0 or levels[i] is None or levels[i - 1] is None
        else landscape_distance(levels[i - 1], levels[i], GRID)  # type: ignore[arg-type]
        for i in range(len(levels))
    ]
    assert [w.l1 for w in got] == l1
    assert [w.complexity for w in got] == expected_scores
    assert [w.transition for w in got] == transitions(distances)


def test_a_window_without_a_distance_has_no_shift_score_and_says_why() -> None:
    diagrams: list[np.ndarray | None] = list(series(6, 2))
    diagrams[3] = None
    skipped = [None, None, None, "fewer than 8 assets", None, None]
    got = at_scale(diagrams, skipped, step=126, scale=2.0, grid=GRID)
    assert got[0].shift.reason == FIRST_WINDOW and got[0].transition is None
    assert got[3].shift.reason == "fewer than 8 assets" and got[3].levels is None
    assert got[4].shift.reason == PREVIOUS_SKIPPED and got[4].transition is None
    assert got[1].transition is not None


def test_a_jump_in_the_landscape_gives_a_high_shift_score() -> None:
    # 60 quiet windows whose loop varies a little, then one whose loop is far longer
    rng = np.random.default_rng(5)
    quiet = [h1((1.0, 1.10 + 0.01 * float(rng.random()))) for _ in range(60)]
    diagrams: list[np.ndarray | None] = [*quiet, h1((1.0, 1.6))]
    got = at_scale(diagrams, [None] * 61, step=5, scale=2.0, grid=GRID)
    last = got[-1]
    assert last.shift.value is not None and last.shift.value > 99
    assert last.transition is not None and last.transition.flagged
    assert got[10].shift.reason == INSUFFICIENT_HISTORY  # fewer than M = 51 earlier distances


def test_each_window_reports_the_loops_born_by_the_scale_and_their_persistence() -> None:
    diagrams: list[np.ndarray | None] = [h1((0.5, 0.7), (0.9, 1.4), (1.2, 1.3)), None]
    got = at_scale(diagrams, [None, "fewer than 8 assets"], step=5, scale=1.0, grid=GRID)
    # (0.5, 0.7) and (0.9, 1.0) are born by 1.0; (1.2, 1.3) is not
    assert got[0].loops == 2
    assert got[0].persistence == pytest.approx(0.2 + 0.1)
    assert got[1].loops is None and got[1].persistence is None


def test_below_every_birth_there_is_no_loop_and_so_no_variation() -> None:
    diagrams: list[np.ndarray | None] = list(series(60, 3))
    got = at_scale(diagrams, [None] * 60, step=5, scale=0.0, grid=GRID)
    assert all(w.l1 == 0.0 for w in got)
    assert got[-1].complexity.reason == NO_VARIATION
    assert got[-1].shift.reason == NO_VARIATION


def test_lowering_the_scale_changes_the_results() -> None:
    diagrams: list[np.ndarray | None] = list(series(60, 4))
    births = sorted(b for d in diagrams if d is not None for b, _ in d.tolist())
    middle = births[len(births) // 2]
    full = at_scale(diagrams, [None] * 60, step=5, scale=2.0, grid=GRID)
    lower = at_scale(diagrams, [None] * 60, step=5, scale=middle, grid=GRID)
    assert sum(w.l1 or 0.0 for w in lower) < sum(w.l1 or 0.0 for w in full)


def test_a_diagram_must_be_given_exactly_for_the_analysed_windows() -> None:
    with pytest.raises(ValueError, match="exactly when"):
        at_scale([None], [None], step=5, scale=1.0, grid=GRID)
    with pytest.raises(ValueError, match="one entry per window"):
        at_scale([h1()], [], step=5, scale=1.0, grid=GRID)
