"""The Vietoris-Rips complex of one window at a chosen scale, with its live loops (C-FR-23).

The page lets the user pick a filtration scale ``epsilon`` and shows the complex at that scale
on the complex, homology and landscape stages. This module computes what is drawn there, from
the window's stored distance matrix:

- the edges ``{i, j}`` with ``D[i, j] <= epsilon`` and the filled triangles, whose three edges
  are all at or below ``epsilon`` (a Rips simplex enters at its diameter);
- the connected components of that graph (Betti 0 at ``epsilon``);
- every H1 feature alive at ``epsilon`` (``birth <= epsilon < death``), with one loop that
  represents it.

giotto-ph builds the filtration in single precision and the stored diagram holds its values, so
every comparison here is made on the distances rounded to single precision: an edge is present
at ``epsilon`` when ``float32(D[i, j]) <= epsilon``. The page's default scale is a stored birth,
so at that scale the loop it names is alive and its edge is drawn.

giotto-ph reports, for each finite H1 pair, the edge whose entry created the loop and the edge
whose entry closed it (``return_generators``). The birth and death returned here are the
lengths of those two edges, so they equal the stored diagram's pair. The loop drawn for a
feature is the shortest cycle, in edges, through its birth edge among the edges present at its
birth: a cycle of the complex at the birth scale that contains the edge which created the
feature. It is one representative of the feature, not the only one.

References: H. Edelsbrunner and J. Harer, "Computational Topology: An Introduction", AMS (2010),
chapter VII (persistence pairs and their creating and destroying simplices); U. Bauer,
"Ripser", J. Applied and Computational Topology 5 (2021) 391-423.
"""

from collections import deque
from dataclasses import dataclass

import numpy as np
from gph import ripser_parallel
from numpy.typing import NDArray

SCALE_MAX = 2.0
"""The largest correlation distance ``sqrt(2 * (1 - rho))``, so the largest useful scale."""


@dataclass(frozen=True)
class Loop:
    """An H1 feature alive at the chosen scale, and one cycle of assets that represents it.

    ``cycle`` lists asset indices in order around the loop, starting with the two ends of the
    edge that created the feature; consecutive indices (and the last and the first) are joined
    by an edge present at ``birth``.
    """

    birth: float
    death: float
    cycle: tuple[int, ...]


@dataclass(frozen=True)
class ComplexAt:
    """The complex of one window at ``scale``."""

    scale: float
    edges: list[tuple[int, int]]
    triangles: list[tuple[int, int, int]]
    components: int
    loops: list[Loop]


def _check(distance: NDArray[np.float64], scale: float) -> NDArray[np.float64]:
    matrix = np.asarray(distance, dtype=np.float64)
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        raise ValueError("the distance matrix must be square")
    if not 0.0 <= scale <= SCALE_MAX:
        raise ValueError(f"the scale must lie in [0, {SCALE_MAX}]")
    return matrix


def _components(n: int, edges: list[tuple[int, int]]) -> int:
    parent = list(range(n))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    count = n
    for i, j in edges:
        a, b = root(i), root(j)
        if a != b:
            parent[max(a, b)] = min(a, b)
            count -= 1
    return count


def _shortest_cycle(single: NDArray[np.float64], u: int, v: int, birth: float) -> tuple[int, ...]:
    """The fewest-edge path from ``u`` to ``v`` without the edge ``{u, v}``, among the edges
    present at ``birth``, closed into a cycle. Neighbours are visited in index order, so the
    result does not depend on anything but the matrix. Empty if no such path exists."""
    n = single.shape[0]
    present = single <= birth
    previous = {u: u}
    queue = deque([u])
    while queue:
        node = queue.popleft()
        if node == v:
            break
        for nxt in range(n):
            if nxt == node or nxt in previous or not present[node, nxt]:
                continue
            if {node, nxt} == {u, v}:
                continue
            previous[nxt] = node
            queue.append(nxt)
    if v not in previous:
        return ()
    path = [v]
    while path[-1] != u:
        path.append(previous[path[-1]])
    # path runs v -> ... -> u; the cycle starts with the birth edge u, v and walks back to u
    return (u, *path[:-1])


def complex_at(distance: NDArray[np.float64], scale: float) -> ComplexAt:
    """The Vietoris-Rips complex of ``distance`` at ``scale`` and the loops alive there.

    With ``S = float32(D)``, the distances as giotto-ph's filtration holds them:
    ``edges``: ``{(i, j) : i < j, S[i, j] <= scale}``.
    ``triangles``: ``{(i, j, k) : i < j < k, max(S[i, j], S[i, k], S[j, k]) <= scale}``.
    ``components``: Betti 0 at ``scale``, the connected components of the edges.
    ``loops``: the H1 pairs ``(b, d)`` with ``b <= scale < d`` and ``d > b``, sorted by birth
    then death, each with the shortest cycle through the edge that created it.

    ``beta_1(scale) = #{(b, d) in Dgm_1 : b <= scale < d} = len(loops)``.

    Raises ``ValueError`` for a matrix that is not square or a scale outside [0, 2].

    Reference: Edelsbrunner, H. and Harer, J. (2010), Computational Topology: An Introduction,
    AMS, ch. III (the Vietoris-Rips complex) and ch. VII (persistence pairs); Lane C guide §7.7.
    """
    matrix = _check(distance, scale)
    n = matrix.shape[0]
    # edges tied in single precision but a few ulps apart in float64 enter together
    single = matrix.astype(np.float32).astype(np.float64)
    upper = np.triu(single <= scale, k=1)
    edges = [(int(i), int(j)) for i, j in zip(*np.nonzero(upper), strict=True)]
    adjacent = upper | upper.T
    triangles = [
        (i, j, k) for i, j in edges for k in range(j + 1, n) if adjacent[i, k] and adjacent[j, k]
    ]

    loops: list[Loop] = []
    if n >= 3:
        result = ripser_parallel(
            matrix, metric="precomputed", maxdim=1, n_threads=1, return_generators=True
        )
        generators = np.asarray(result["gens"][1][0], dtype=np.int64).reshape(-1, 4)
        for u, v, x, y in generators.tolist():
            birth = float(single[u, v])
            death = float(single[x, y])
            if death > birth and birth <= scale < death:
                loops.append(Loop(birth, death, _shortest_cycle(single, u, v, birth)))
        loops.sort(key=lambda loop: (loop.birth, loop.death, loop.cycle))

    return ComplexAt(
        scale=scale,
        edges=edges,
        triangles=triangles,
        components=_components(n, edges),
        loops=loops,
    )
