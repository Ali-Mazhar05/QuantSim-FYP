"""Persistence landscapes, their norms and the distance between them (C-FR-10)."""

import math

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from qs_risk.domain.tda import GRID
from qs_risk.domain.tda.landscape import landscape_distance, landscapes, norms
from tests.tda import reference

PAIRS = np.array([[0.2, 0.8], [0.5, 1.1]])

scales = st.floats(0.0, 2.0, allow_nan=False)
pair_lists = st.lists(
    st.tuples(scales, st.floats(1e-6, 2.0, allow_nan=False)).map(lambda p: (p[0], p[0] + p[1])),
    max_size=12,
)
grids = st.lists(st.floats(0.0, 4.0, allow_nan=False), min_size=1, max_size=20)


def test_landscape_levels_match_hand_values() -> None:
    levels = landscapes(PAIRS, grid=np.array([0.5, 0.65, 0.8]))
    assert levels.shape == (5, 3)
    assert levels[0].tolist() == pytest.approx([0.3, 0.15, 0.3], abs=1e-12)
    assert levels[1].tolist() == pytest.approx([0.0, 0.15, 0.0], abs=1e-12)
    assert np.all(levels[2:] == 0.0)


def test_norms_of_a_single_pair_match_closed_forms() -> None:
    # One tent of half-width 0.3: area 0.6^2 / 4, and the integral of its square 0.6^3 / 12.
    # The trapezoid rule on GRID is off by about 3e-5 here
    l1, l2 = norms(landscapes(np.array([[0.2, 0.8]]), GRID), GRID)
    assert l1 == pytest.approx(0.6**2 / 4, rel=1e-3)
    assert l2 == pytest.approx(math.sqrt(0.6**3 / 12), rel=1e-3)


@given(pair_lists, grids, st.integers(1, 6))
def test_fast_landscape_equals_the_reference(
    pairs: list[tuple[float, float]], grid: list[float], k: int
) -> None:
    fast = landscapes(np.array(pairs).reshape(-1, 2), np.array(grid), k)
    assert fast.shape == (k, len(grid))
    assert fast.tolist() == [
        pytest.approx(row, abs=1e-12) for row in reference.landscapes(pairs, grid, k)
    ]


def test_no_pairs_give_a_flat_landscape() -> None:
    levels = landscapes(np.empty((0, 2)), GRID)
    assert levels.shape == (5, 200)
    assert norms(levels, GRID) == (0.0, 0.0)


def test_landscape_distance_is_the_l2_norm_of_the_difference() -> None:
    levels = landscapes(PAIRS, GRID)
    flat = np.zeros_like(levels)
    assert landscape_distance(levels, levels, GRID) == 0.0
    l2 = norms(levels, GRID)[1]
    assert landscape_distance(levels, flat, GRID) == pytest.approx(l2, abs=1e-15)
    assert landscape_distance(levels, flat, GRID) == landscape_distance(flat, levels, GRID)


def test_bad_landscape_inputs_are_refused() -> None:
    with pytest.raises(ValueError, match="at least 1"):
        landscapes(PAIRS, GRID, k=0)
    with pytest.raises(ValueError, match="same shape"):
        landscape_distance(np.zeros((5, 200)), np.zeros((4, 200)), GRID)
