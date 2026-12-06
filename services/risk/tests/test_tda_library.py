"""The TDA library in the risk image works as ADR 07 D4 assumes (C-NFR-13), and the maths
package stays free of I/O (C-NFR-07)."""

import json
import math
import subprocess
import sys

import numpy as np
import pytest
from gph import ripser_parallel

from qs_risk.domain.tda import GRID, MIN_ASSETS, TDA_CODE_VERSION

# The corners of a unit square, in order around it: sides 1, diagonals sqrt(2)
SQUARE = np.array([[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]])


def square_diagrams() -> list[np.ndarray]:
    distances = np.linalg.norm(SQUARE[:, None, :] - SQUARE[None, :, :], axis=-1)
    result = ripser_parallel(distances, metric="precomputed", maxdim=1, n_threads=1)
    return list(result["dgms"])


def test_a_unit_square_has_one_h1_bar_born_at_1_dying_at_root_2() -> None:
    # The loop around the square appears once the four sides join (1) and is filled once
    # the diagonals join (sqrt(2)). giotto-ph computes in single precision, so births and
    # deaths match the exact values only to about 1e-7.
    h1 = square_diagrams()[1]
    assert h1.shape == (1, 2)
    assert h1[0].tolist() == pytest.approx([1.0, math.sqrt(2.0)], abs=1e-6)


def test_the_library_returns_its_precision() -> None:
    # giotto-ph 0.2.4 returns its diagrams in single precision. Recorded so that a library
    # upgrade that changes the precision is noticed
    assert square_diagrams()[1].dtype == np.float32


def test_the_shared_constants_match_adr_07() -> None:
    # The grid (D5), the code version (D9) and the smallest basket (D1, D3)
    assert GRID.shape == (200,)
    assert (GRID[0], GRID[-1]) == (0.0, 2.0)
    assert bool(np.all(np.diff(GRID) > 0))
    assert TDA_CODE_VERSION == "1"
    assert MIN_ASSETS == 8


def test_domain_tda_imports_no_io() -> None:
    # A fresh interpreter, so modules imported by other tests do not count
    script = "import json, sys, qs_risk.domain.tda; print(json.dumps(sorted(sys.modules)))"
    done = subprocess.run(  # noqa: S603 (our own interpreter and a fixed script)
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    loaded = {name.split(".")[0] for name in json.loads(done.stdout)}
    assert {"sqlalchemy", "httpx", "fastapi"} & loaded == set()
