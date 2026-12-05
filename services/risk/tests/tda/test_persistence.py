"""Rips persistence on known shapes (C-FR-08), and its order invariance and stability (C-FR-09,
C-NFR-04)."""

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from hypothesis.extra.numpy import arrays
from numpy.typing import NDArray
from persim import bottleneck

from qs_risk.domain.tda.betti import betti_curve
from qs_risk.domain.tda.distance import correlation_distance
from qs_risk.domain.tda.persistence import rips_diagrams


def euclidean(points: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.linalg.norm(points[:, None, :] - points[None, :, :], axis=-1)


def regular_polygon(sides: int, radius: float, centre: tuple[float, float]) -> NDArray[np.float64]:
    angles = 2.0 * np.pi * np.arange(sides) / sides
    x = centre[0] + radius * np.cos(angles)
    y = centre[1] + radius * np.sin(angles)
    return np.column_stack([x, y])


entries = st.builds(
    lambda size, sign: size * sign, st.floats(1e-3, 10.0), st.sampled_from([-1.0, 1.0])
)


@st.composite
def correlation_distances(draw: st.DrawFn) -> NDArray[np.float64]:
    """The distance matrix of a valid correlation matrix of 3 to 12 assets."""
    n = draw(st.integers(3, 12))
    x = draw(arrays(np.float64, (n, draw(st.integers(2, 6))), elements=entries))
    gram = x @ x.T
    scale = np.sqrt(np.diag(gram))
    return correlation_distance(np.clip(gram / np.outer(scale, scale), -1.0, 1.0))


def test_a_circle_has_one_long_h1_bar() -> None:
    diagrams = rips_diagrams(euclidean(regular_polygon(20, 1.0, (0.0, 0.0))))
    long = diagrams.h1[diagrams.h1[:, 1] - diagrams.h1[:, 0] > 0.5]
    assert long.shape == (1, 2)
    # Born when neighbours join (2 sin(pi/20)), filled when the chords over 7 steps join
    assert long[0].tolist() == pytest.approx(
        [2.0 * np.sin(np.pi / 20), 2.0 * np.sin(7.0 * np.pi / 20)], abs=1e-6
    )


def test_two_clusters_give_beta0_of_2_at_the_gap_scale() -> None:
    # Inside a pentagon distances are at most 0.1; between the two they are at least 0.9
    points = np.vstack([regular_polygon(5, 0.05, (0.0, 0.0)), regular_polygon(5, 0.05, (1.0, 0.0))])
    diagrams = rips_diagrams(euclidean(points))
    beta0 = betti_curve(diagrams.h0, np.linspace(0.2, 0.8, 61), essential=1)
    assert np.all(beta0 == 2)


@given(correlation_distances(), st.data())
def test_reordering_assets_gives_an_identical_diagram(
    distance: NDArray[np.float64], data: st.DataObject
) -> None:
    order = np.array(data.draw(st.permutations(range(distance.shape[0]))))
    before = rips_diagrams(distance)
    after = rips_diagrams(distance[np.ix_(order, order)])
    assert np.array_equal(before.h0, after.h0)
    assert np.array_equal(before.h1, after.h1)


@given(correlation_distances(), st.data())
def test_bottleneck_distance_is_at_most_the_perturbation(
    distance: NDArray[np.float64], data: st.DataObject
) -> None:
    n = distance.shape[0]
    noise = data.draw(arrays(np.float64, (n, n), elements=st.floats(-0.1, 0.1, allow_nan=False)))
    noise = (noise + noise.T) / 2.0
    np.fill_diagonal(noise, 0.0)
    perturbed = np.clip(distance + noise, 0.0, None)
    shift = float(np.max(np.abs(distance - perturbed)))

    before, after = rips_diagrams(distance), rips_diagrams(perturbed)

    # Only finite pairs reach persim (no warning); 1e-6 covers giotto-ph's single precision
    assert bottleneck(before.h0, after.h0) <= shift + 1e-6
    assert bottleneck(before.h1, after.h1) <= shift + 1e-6


def test_pairs_are_finite_sorted_float64_with_death_after_birth() -> None:
    rng = np.random.default_rng(5)
    diagrams = rips_diagrams(euclidean(rng.standard_normal((30, 2))))
    for pairs in (diagrams.h0, diagrams.h1):
        assert pairs.dtype == np.float64
        assert pairs.ndim == 2 and pairs.shape[1] == 2
        assert np.all(np.isfinite(pairs))
        assert np.all(pairs[:, 1] > pairs[:, 0])
        assert [tuple(p) for p in pairs] == sorted(tuple(p) for p in pairs)
    # 30 points merge into one component: 29 finite H0 pairs, the infinite one left out
    assert diagrams.h0.shape == (29, 2)


def test_the_distance_matrix_must_be_square() -> None:
    with pytest.raises(ValueError, match="square"):
        rips_diagrams(np.zeros((2, 3)))
