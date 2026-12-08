"""The complex at a chosen scale and its live loops (C-FR-23)."""

import math
from collections.abc import Sequence

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from qs_risk.domain.tda.filtration import complex_at
from qs_risk.domain.tda.persistence import rips_diagrams

ROOT2 = math.sqrt(2.0)


def euclidean(points: Sequence[tuple[float, float]]) -> np.ndarray:
    p = np.asarray(points, dtype=np.float64)
    return np.sqrt(((p[:, None, :] - p[None, :, :]) ** 2).sum(-1))


SQUARE = euclidean([(0, 0), (1, 0), (1, 1), (0, 1)])


def edges_of(cycle: tuple[int, ...]) -> set[frozenset[int]]:
    return {frozenset((cycle[i], cycle[(i + 1) % len(cycle)])) for i in range(len(cycle))}


def test_a_unit_square_below_its_sides_has_four_components_and_no_loop() -> None:
    c = complex_at(SQUARE, 0.5)
    assert c.edges == [] and c.triangles == []
    assert c.components == 4
    assert c.loops == []


def test_a_unit_square_between_side_and_diagonal_has_one_loop_through_all_four() -> None:
    c = complex_at(SQUARE, 1.2)
    assert c.edges == [(0, 1), (0, 3), (1, 2), (2, 3)]
    assert c.triangles == []
    assert c.components == 1
    [loop] = c.loops
    assert loop.birth == pytest.approx(1.0)
    assert loop.death == pytest.approx(ROOT2)
    assert sorted(loop.cycle) == [0, 1, 2, 3]
    assert edges_of(loop.cycle) <= {frozenset(e) for e in c.edges}


def test_at_the_diagonal_the_square_is_filled_and_the_loop_is_gone() -> None:
    c = complex_at(SQUARE, 1.5)
    assert len(c.edges) == 6
    assert c.triangles == [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]
    assert c.loops == []


def test_a_loop_is_alive_at_its_birth_and_gone_at_its_death() -> None:
    assert len(complex_at(SQUARE, 1.0).loops) == 1
    assert complex_at(SQUARE, ROOT2).loops == []


def test_a_triangle_never_has_a_loop() -> None:
    triangle = euclidean([(0, 0), (1, 0), (0.5, 0.8)])
    for scale in (0.5, 0.95, 1.0, 1.5):
        assert complex_at(triangle, scale).loops == []


def test_two_distant_squares_have_two_loops_on_their_own_assets() -> None:
    points = [(0, 0), (1, 0), (1, 1), (0, 1), (10, 0), (11, 0), (11, 1), (10, 1)]
    distance = euclidean(points) / 10.0  # keep every distance within [0, 2]
    c = complex_at(distance, 0.12)
    assert c.components == 2
    assert sorted(sorted(loop.cycle) for loop in c.loops) == [[0, 1, 2, 3], [4, 5, 6, 7]]


def test_a_hexagon_loop_goes_round_all_six_assets() -> None:
    hexagon = euclidean([(math.cos(k * math.pi / 3), math.sin(k * math.pi / 3)) for k in range(6)])
    [loop] = complex_at(hexagon, 1.2).loops
    assert sorted(loop.cycle) == [0, 1, 2, 3, 4, 5]
    sides = {frozenset((k, (k + 1) % 6)) for k in range(6)}
    assert frozenset(loop.cycle[:2]) in sides  # it starts with the edge that created it
    assert edges_of(loop.cycle) == sides


def test_an_edge_rounded_down_to_single_precision_is_present_at_its_stored_length() -> None:
    length = 1.3  # float32 rounds it down, as the stored diagram holds it
    stored = float(np.float32(length))
    assert stored < length
    c = complex_at(np.array([[0.0, length], [length, 0.0]]), stored)
    assert c.edges == [(0, 1)] and c.components == 1


@pytest.mark.parametrize("scale", [-0.01, 2.01, math.nan])
def test_a_scale_outside_0_to_2_is_refused(scale: float) -> None:
    with pytest.raises(ValueError, match="scale"):
        complex_at(SQUARE, scale)


def test_a_matrix_that_is_not_square_is_refused() -> None:
    with pytest.raises(ValueError, match="square"):
        complex_at(np.zeros((3, 4)), 1.0)


def test_two_assets_have_no_loop() -> None:
    c = complex_at(np.array([[0.0, 0.5], [0.5, 0.0]]), 1.0)
    assert c.edges == [(0, 1)] and c.components == 1 and c.loops == []


coordinates = st.floats(-0.6, 0.6, allow_nan=False)
clouds = st.lists(st.tuples(coordinates, coordinates), min_size=3, max_size=14, unique=True)


@settings(max_examples=200, deadline=None)
@given(clouds, st.floats(0.0, 2.0, allow_nan=False))
def test_the_live_loops_are_the_stored_diagrams_pairs_alive_at_the_scale(
    points: list[tuple[float, float]], scale: float
) -> None:
    distance = euclidean(points)
    c = complex_at(distance, scale)
    h1 = rips_diagrams(distance).h1
    # both read the single-precision filtration, so the pairs agree exactly
    assert sorted((loop.birth, loop.death) for loop in c.loops) == sorted(
        (b, d) for b, d in h1.tolist() if b <= scale < d
    )
    assert c.components == 1 + sum(1 for _, d in rips_diagrams(distance).h0.tolist() if scale < d)
    single = distance.astype(np.float32)  # the precision giotto-ph's filtration uses
    for loop in c.loops:
        assert len(loop.cycle) >= 4  # a loop needs at least four assets: three would be filled
        for edge in edges_of(loop.cycle):
            i, j = sorted(edge)
            assert single[i, j] <= np.float32(loop.birth)


@settings(max_examples=100, deadline=None)
@given(clouds)
def test_at_a_stored_birth_its_loop_is_alive_and_its_edge_drawn(
    points: list[tuple[float, float]],
) -> None:
    # the page starts the slider at a stored birth, which giotto-ph rounded to single precision
    distance = euclidean(points)
    for birth, death in rips_diagrams(distance).h1.tolist():
        c = complex_at(distance, birth)
        [loop] = [lp for lp in c.loops if (lp.birth, lp.death) == (birth, death)]
        assert tuple(sorted(loop.cycle[:2])) in c.edges


@settings(max_examples=100, deadline=None)
@given(clouds, st.floats(0.0, 2.0, allow_nan=False), st.randoms(use_true_random=False))
def test_reordering_the_assets_gives_the_same_complex(
    points: list[tuple[float, float]], scale: float, rng: object
) -> None:
    order = list(range(len(points)))
    rng.shuffle(order)  # type: ignore[attr-defined]
    a = complex_at(euclidean(points), scale)
    b = complex_at(euclidean([points[i] for i in order]), scale)
    relabel = {new: old for new, old in enumerate(order)}
    assert a.components == b.components
    assert len(a.edges) == len(b.edges) and len(a.triangles) == len(b.triangles)
    assert sorted((lp.birth, lp.death) for lp in a.loops) == pytest.approx(
        sorted((lp.birth, lp.death) for lp in b.loops)
    )
    assert {frozenset(relabel[i] for i in e) for e in b.edges} == {frozenset(e) for e in a.edges}
