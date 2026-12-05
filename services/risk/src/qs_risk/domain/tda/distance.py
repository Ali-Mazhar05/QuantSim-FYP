"""From a correlation window to a valid distance matrix (ADR 07 D3, C-FR-07).

References: R. N. Mantegna, "Hierarchical structure in financial markets", European Physical
Journal B 11 (1999) 193-197, for the correlation distance; M. Gidea and Y. Katz, "Topological
data analysis of financial time series: landscapes of crashes", Physica A 491 (2018) 820-834,
for its use with persistent homology.
"""

import math
from dataclasses import dataclass

import numpy as np
from numpy.typing import NDArray

from qs_risk.domain.tda import MIN_ASSETS


@dataclass(frozen=True)
class Dropped:
    """An asset left out of a window, with the market service's reason for it."""

    symbol: str
    reason: str


@dataclass(frozen=True, eq=False)
class CleanWindow:
    """A window with every undefined correlation removed.

    ``rho`` is the correlation matrix of the kept ``symbols``, in their original order. When
    fewer than ``MIN_ASSETS`` remain, ``skipped_reason`` says so and the window is not analysed.
    """

    rho: NDArray[np.float64]
    symbols: tuple[str, ...]
    dropped: tuple[Dropped, ...]
    skipped_reason: str | None


def clean_window(
    matrix: list[list[float | None]], symbols: list[str], reasons: dict[str, str]
) -> CleanWindow:
    """Drops assets until every remaining correlation is defined.

    ``None`` marks an undefined cell. While any cell among the remaining assets is undefined,
    the asset with the most undefined cells is dropped (ties: the symbol that sorts first) and
    recorded with ``reasons[symbol]``, the market service's reason (``constant_series`` or
    ``insufficient_observations``). With fewer than ``MIN_ASSETS`` left, the window is skipped
    with the reason ``"<k> assets with a defined correlation, at least 8 needed"``.

    Rule: drop a* = argmax_a #{j : rho[a, j] is None} until no cell is undefined; skip when
    k = len(kept) < MIN_ASSETS.

    Raises ``ValueError`` for a matrix that is not square, does not match ``symbols``, holds a
    value outside [-1, 1], or has an undefined cell for an asset without a reason.

    Reference: Lane C guide §7.7 (correlation window); ADR 07 D3.
    """
    n = len(symbols)
    if len(set(symbols)) != n:
        raise ValueError("symbols must be distinct")
    if len(matrix) != n or any(len(row) != n for row in matrix):
        raise ValueError(f"the matrix must be {n} x {n}, one row and column per symbol")
    for row in matrix:
        for cell in row:
            if cell is not None and not (math.isfinite(cell) and -1.0 <= cell <= 1.0):
                raise ValueError(f"a correlation must lie in [-1, 1], got {cell}")

    kept = list(range(n))
    dropped: list[Dropped] = []
    while True:
        undefined = {i: sum(matrix[i][j] is None for j in kept) for i in kept}
        if not any(undefined.values()):
            break
        worst = min(kept, key=lambda i: (-undefined[i], symbols[i]))
        symbol = symbols[worst]
        if symbol not in reasons:
            raise ValueError(f"{symbol} has an undefined correlation but no reason")
        dropped.append(Dropped(symbol, reasons[symbol]))
        kept.remove(worst)

    rho = np.array([[matrix[i][j] for j in kept] for i in kept], dtype=np.float64)
    rho = rho.reshape(len(kept), len(kept))
    skipped = None
    if len(kept) < MIN_ASSETS:
        skipped = f"{len(kept)} assets with a defined correlation, at least {MIN_ASSETS} needed"
    return CleanWindow(rho, tuple(symbols[i] for i in kept), tuple(dropped), skipped)


def correlation_distance(rho: NDArray[np.float64]) -> NDArray[np.float64]:
    """The correlation distance ``D = sqrt(max(0, 2 * (1 - rho)))``, with values in [0, 2].

    For standardised return series this is their Euclidean distance, so it is a metric
    (Mantegna 1999). ``max(0, .)``, the symmetrisation ``D = (D + D.T) / 2`` and the zero
    diagonal only remove rounding errors.

    Reference: Mantegna, R. N. (1999), "Hierarchical structure in financial markets",
    European Physical Journal B 11, 193-197.
    """
    values = np.asarray(rho, dtype=np.float64)
    if values.ndim != 2 or values.shape[0] != values.shape[1]:
        raise ValueError("rho must be a square matrix")
    distance = np.sqrt(np.maximum(0.0, 2.0 * (1.0 - values)))
    distance = (distance + distance.T) / 2.0
    np.fill_diagonal(distance, 0.0)
    return distance
