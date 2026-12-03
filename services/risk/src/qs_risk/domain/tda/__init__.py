"""Topological data analysis of rolling correlation matrices (ADR 07).

Pure functions on NumPy arrays; they import only NumPy, SciPy and giotto-ph (``gph``).
The constants below are shared by every stage of the pipeline.
"""

import numpy as np

GRID = np.linspace(0.0, 2.0, 200)
"""The 200 filtration values where Betti curves and landscapes are evaluated (ADR 07 D5).

A correlation distance ``sqrt(2 * (1 - rho))`` lies in [0, 2], so the grid covers every scale.
"""

TDA_CODE_VERSION = "1"
"""Stored with every analysis (C-NFR-09, ADR 07 D9). Raise it whenever a formula changes."""

MIN_ASSETS = 8
"""The fewest assets an analysis basket or a kept window may have (ADR 07 D1 and D3)."""
