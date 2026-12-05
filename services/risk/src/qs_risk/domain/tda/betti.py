"""Betti curves (ADR 07 D5, C-FR-10).

Reference: H. Edelsbrunner and J. Harer, "Computational Topology: An Introduction", AMS
(2010), section VII.1 (persistent Betti numbers).
"""

import numpy as np
from numpy.typing import NDArray


def betti_curve(
    pairs: NDArray[np.float64], grid: NDArray[np.float64], essential: int = 0
) -> NDArray[np.int64]:
    """The Betti number at each grid value ``e``.

    ``beta_k(e) = #{(b, d) in Dgm_k : b <= e < d} + essential``.

    ``essential`` counts the features that never die: 1 for H0 (the infinite bar left out of
    the stored pairs), 0 for H1.

    Reference: Edelsbrunner, H. and Harer, J. (2010), Computational Topology: An
    Introduction, AMS, ch. VII (Betti numbers of a filtration); Lane C guide §7.7.
    """
    values = np.asarray(pairs, dtype=np.float64).reshape(-1, 2)
    scale = np.asarray(grid, dtype=np.float64)[:, None]
    alive = (values[:, 0][None, :] <= scale) & (scale < values[:, 1][None, :])
    return alive.sum(axis=1).astype(np.int64) + np.int64(essential)
