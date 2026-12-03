"""Correlations become a valid distance; undefined assets are dropped and recorded (C-FR-07)."""

import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st
from hypothesis.extra.numpy import arrays
from numpy.typing import NDArray

from qs_risk.domain.tda.distance import Dropped, clean_window, correlation_distance

SYMBOLS = [f"S{i:02d}" for i in range(1, 10)]


def normalise(gram: NDArray[np.float64]) -> NDArray[np.float64]:
    """A Gram matrix scaled to a unit diagonal, clamped to [-1, 1] as the market service does."""
    scale = np.sqrt(np.diag(gram))
    return np.asarray(np.clip(gram / np.outer(scale, scale), -1.0, 1.0), dtype=np.float64)


# Every entry at least 1e-3 in size, so every row has a norm well above 1e-6. Drawn as a
# size and a sign, so no draw is thrown away
entries = st.builds(
    lambda size, sign: size * sign, st.floats(1e-3, 10.0), st.sampled_from([-1.0, 1.0])
)


@st.composite
def factor_matrices(draw: st.DrawFn) -> NDArray[np.float64]:
    n = draw(st.integers(3, 12))
    k = draw(st.integers(2, 6))
    return draw(arrays(np.float64, (n, k), elements=entries))


def valid_rho(n: int, seed: int) -> list[list[float | None]]:
    rng = np.random.default_rng(seed)
    x = rng.standard_normal((n, 4))
    return [[float(v) for v in row] for row in normalise(x @ x.T)]


def blank(matrix: list[list[float | None]], index: int) -> None:
    """Makes every cell of one asset undefined, diagonal included, as for a constant series."""
    for j in range(len(matrix)):
        matrix[index][j] = None
        matrix[j][index] = None


@given(factor_matrices())
def test_the_distance_is_a_metric(x: NDArray[np.float64]) -> None:
    d = correlation_distance(normalise(x @ x.T))
    assert np.array_equal(d, d.T)
    assert np.all(np.diag(d) == 0.0)
    assert np.all((d >= 0.0) & (d <= 2.0))
    # d(i, j) <= d(i, k) + d(k, j) for every i, j, k. Near-identical assets break it by
    # about 2e-8 in floating point
    through = d[:, :, None] + d[None, :, :]  # through[i, k, j] = d(i, k) + d(k, j)
    assert np.all(d[:, None, :] <= through + 1e-7)


def test_a_constant_asset_is_dropped_with_its_reason() -> None:
    matrix = valid_rho(9, seed=1)
    original = np.array(matrix, dtype=np.float64)
    blank(matrix, 3)

    clean = clean_window(matrix, SYMBOLS, {"S04": "constant_series"})

    assert clean.dropped == (Dropped("S04", "constant_series"),)
    assert clean.symbols == tuple(s for s in SYMBOLS if s != "S04")
    kept = [i for i in range(9) if i != 3]
    assert np.array_equal(clean.rho, original[np.ix_(kept, kept)])
    assert clean.skipped_reason is None


def test_fewer_than_8_assets_skip_the_window_with_a_reason() -> None:
    matrix = valid_rho(8, seed=2)
    blank(matrix, 1)

    clean = clean_window(matrix, SYMBOLS[:8], {"S02": "insufficient_observations"})

    assert clean.dropped == (Dropped("S02", "insufficient_observations"),)
    assert clean.symbols == tuple(s for s in SYMBOLS[:8] if s != "S02")
    assert clean.skipped_reason == "7 assets with a defined correlation, at least 8 needed"


def test_ties_drop_the_symbol_that_sorts_first() -> None:
    # One undefined pair: S05 and S06 have one undefined cell each, so S05 goes, which also
    # removes S06's only undefined cell
    matrix = valid_rho(9, seed=3)
    matrix[4][5] = matrix[5][4] = None
    reasons = {"S05": "insufficient_observations", "S06": "insufficient_observations"}

    clean = clean_window(matrix, SYMBOLS, reasons)

    assert clean.dropped == (Dropped("S05", "insufficient_observations"),)
    assert "S06" in clean.symbols


def test_the_asset_with_most_undefined_cells_goes_first() -> None:
    matrix = valid_rho(9, seed=4)
    blank(matrix, 8)  # S09: every cell undefined
    matrix[0][1] = matrix[1][0] = None  # S01 and S02 share one undefined cell
    reasons = {s: "insufficient_observations" for s in SYMBOLS} | {"S09": "constant_series"}

    clean = clean_window(matrix, SYMBOLS, reasons)

    assert [d.symbol for d in clean.dropped] == ["S09", "S01"]
    assert clean.skipped_reason == "7 assets with a defined correlation, at least 8 needed"


def test_a_window_with_no_defined_correlation_keeps_nothing() -> None:
    matrix: list[list[float | None]] = [[None] * 9 for _ in range(9)]
    reasons = dict.fromkeys(SYMBOLS, "insufficient_observations")

    clean = clean_window(matrix, SYMBOLS, reasons)

    assert [d.symbol for d in clean.dropped] == SYMBOLS
    assert clean.rho.shape == (0, 0)
    assert clean.skipped_reason == "0 assets with a defined correlation, at least 8 needed"


@pytest.mark.parametrize(
    ("matrix", "symbols", "reasons", "message"),
    [
        ([[1.0, 0.5], [0.5, 1.0]], ["A", "A"], {}, "distinct"),
        ([[1.0, 0.5]], ["A", "B"], {}, "2 x 2"),
        ([[1.0, 1.5], [1.5, 1.0]], ["A", "B"], {}, r"\[-1, 1\]"),
        ([[1.0, float("nan")], [float("nan"), 1.0]], ["A", "B"], {}, r"\[-1, 1\]"),
        ([[1.0, None], [None, 1.0]], ["A", "B"], {}, "no reason"),
    ],
)
def test_bad_windows_are_refused(
    matrix: list[list[float | None]], symbols: list[str], reasons: dict[str, str], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        clean_window(matrix, symbols, reasons)


def test_the_distance_needs_a_square_matrix() -> None:
    with pytest.raises(ValueError, match="square"):
        correlation_distance(np.ones((2, 3)))
