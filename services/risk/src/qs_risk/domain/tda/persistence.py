"""Vietoris-Rips persistence diagrams in dimensions 0 and 1 (ADR 07 D4, C-FR-08, C-FR-09).

References: H. Edelsbrunner and J. Harer, "Computational Topology: An Introduction", AMS
(2010), chapters IV and VII; U. Bauer, "Ripser: efficient computation of Vietoris-Rips
persistence barcodes", Journal of Applied and Computational Topology 5 (2021) 391-423, which
giotto-ph implements in parallel (J. Burella Perez et al., "giotto-ph", 2021).
"""

from dataclasses import dataclass

import numpy as np
from gph import ripser_parallel
from numpy.typing import NDArray


@dataclass(frozen=True, eq=False)
class Diagrams:
    """The finite persistence pairs of one window, as float64 arrays of shape (k, 2).

    Each row is ``(birth, death)`` with ``death > birth``, sorted by birth, then death. The one
    infinite H0 bar is not stored: it is always present and is counted in Betti 0 instead.
    """

    h0: NDArray[np.float64]
    h1: NDArray[np.float64]


def _finite_pairs(diagram: NDArray[np.floating]) -> NDArray[np.float64]:
    pairs = np.asarray(diagram, dtype=np.float64).reshape(-1, 2)
    pairs = pairs[np.isfinite(pairs[:, 1]) & (pairs[:, 1] > pairs[:, 0])]
    order = np.lexsort((pairs[:, 1], pairs[:, 0]))
    return pairs[order]


def rips_diagrams(distance: NDArray[np.float64]) -> Diagrams:
    """The H0 and H1 diagrams of the Vietoris-Rips filtration of a distance matrix.

    A simplex enters at its diameter, the largest distance between two of its vertices. A pair
    ``(b, d)`` is a feature born at scale ``b`` and gone at scale ``d``. giotto-ph computes in
    single precision, so births and deaths match exact values only to about 1e-7.

    Filtration value of a simplex s: ``f(s) = max_{i, j in s} D[i, j]``; ``Dgm_k`` holds the
    (birth, death) of each k-dimensional class of the filtration, k = 0, 1.

    Reference: Bauer, U. (2021), "Ripser: efficient computation of Vietoris-Rips persistence
    barcodes", J. Applied and Computational Topology 5, 391-423; Perez, J. B., Hauke, S.,
    Lupo, U., Caorsi, M. and Dassatti, A. (2021), "giotto-ph: a Python library for
    high-performance computation of persistent homology of Vietoris-Rips filtrations",
    arXiv:2107.05412.
    """
    matrix = np.asarray(distance, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise ValueError("the distance matrix must be square")
    dgms = ripser_parallel(matrix, metric="precomputed", maxdim=1, n_threads=1)["dgms"]
    return Diagrams(h0=_finite_pairs(dgms[0]), h1=_finite_pairs(dgms[1]))
