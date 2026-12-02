"""Slow, obvious versions of the Betti curve and the landscapes, straight from their
definitions, for checking the vectorised code against."""


def betti_curve(
    pairs: list[tuple[float, float]], grid: list[float], essential: int = 0
) -> list[int]:
    """Counts, at each grid value e, the pairs with b <= e < d, plus the essential bars."""
    return [essential + sum(1 for b, d in pairs if b <= e < d) for e in grid]


def landscapes(
    pairs: list[tuple[float, float]], grid: list[float], k: int = 5
) -> list[list[float]]:
    """At each grid value t, sorts the tents max(0, min(t - b, d - t)) and keeps the k largest."""
    levels = [[0.0] * len(grid) for _ in range(k)]
    for column, t in enumerate(grid):
        tents = sorted((max(0.0, min(t - b, d - t)) for b, d in pairs), reverse=True)
        for level, height in enumerate(tents[:k]):
            levels[level][column] = height
    return levels
