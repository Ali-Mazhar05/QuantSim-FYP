"""Betti curves (C-FR-10)."""

import numpy as np
from hypothesis import given
from hypothesis import strategies as st

from qs_risk.domain.tda.betti import betti_curve
from tests.tda import reference

PAIRS = np.array([[0.2, 0.8], [0.5, 1.1]])

scales = st.floats(0.0, 2.0, allow_nan=False)
pair_lists = st.lists(
    st.tuples(scales, st.floats(1e-6, 2.0, allow_nan=False)).map(lambda p: (p[0], p[0] + p[1])),
    max_size=12,
)
grids = st.lists(st.floats(0.0, 4.0, allow_nan=False), min_size=1, max_size=20)


def test_betti_counts_match_a_hand_checked_diagram() -> None:
    grid = np.array([0.1, 0.3, 0.6, 0.9, 1.2])
    assert betti_curve(PAIRS, grid).tolist() == [0, 1, 2, 1, 0]


def test_the_essential_bar_adds_one_everywhere() -> None:
    grid = np.array([0.1, 0.3, 0.6, 0.9, 1.2])
    assert betti_curve(PAIRS, grid, essential=1).tolist() == [1, 2, 3, 2, 1]
    assert betti_curve(np.empty((0, 2)), grid, essential=1).tolist() == [1] * 5


@given(pair_lists, grids, st.integers(0, 1))
def test_fast_betti_equals_the_reference(
    pairs: list[tuple[float, float]], grid: list[float], essential: int
) -> None:
    fast = betti_curve(np.array(pairs).reshape(-1, 2), np.array(grid), essential)
    assert fast.dtype == np.int64
    assert fast.tolist() == reference.betti_curve(pairs, grid, essential)
