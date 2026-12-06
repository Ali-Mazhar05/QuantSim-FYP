"""Correlation files in the market service's response shape (C4), generated for tests.

The recorded fixture (``contracts/fixtures/correlation_rolling_60_5.json``) holds only six names,
fewer than an analysis needs, so the job tests read files written here instead.
"""

import hashlib
import json
from pathlib import Path
from typing import Any

import exchange_calendars as xcals
import numpy as np
from numpy.typing import NDArray

FIRST = "2015-01-02"


def _sessions(count: int) -> list[str]:
    calendar = xcals.get_calendar("XNYS", start=FIRST)
    days = calendar.sessions_in_range(FIRST, calendar.last_session)
    found = [ts.date().isoformat() for ts in days[:count]]
    assert len(found) == count, "the calendar does not reach far enough"
    return found


def _one_factor(n: int, rho: float) -> NDArray[np.float64]:
    matrix = np.full((n, n), rho)
    np.fill_diagonal(matrix, 1.0)
    return matrix


def _loop(n: int, radius: float = 0.9) -> NDArray[np.float64]:
    """The assets equally spaced on a circle of ``radius`` in distance space: rho = 1 - D^2 / 2."""
    steps = np.abs(np.subtract.outer(np.arange(n), np.arange(n)))
    distance = 2.0 * radius * np.sin(np.pi * steps / n)
    return 1.0 - distance**2 / 2.0


def make_correlation_file(
    path: Path,
    n_assets: int,
    n_windows: int,
    seed: int,
    length: int = 60,
    step: int = 5,
    break_at: int | None = None,
) -> Path:
    """Writes ``n_windows`` rolling windows of ``n_assets`` symbols S01..Snn on the XNYS session
    grid from 2015-01-02, a window starting every ``step`` sessions and lasting ``length``.

    Without ``break_at``, each matrix is the Pearson correlation of seeded one-factor returns over
    the window. With it, the output is fixed: every window before ``break_at`` has the one-factor
    matrix with rho = 0.6 everywhere (no H1), and every window from ``break_at`` on has the loop
    matrix (one strong H1 bar), so the landscape distance is zero except at ``break_at``.
    """
    sessions = _sessions((n_windows - 1) * step + length)
    symbols = [f"S{i:02d}" for i in range(1, n_assets + 1)]
    rng = np.random.default_rng(seed)
    windows: list[dict[str, Any]] = []
    for k in range(n_windows):
        if break_at is None:
            loading = rng.uniform(0.3, 0.9, n_assets)
            factor = rng.standard_normal(length)
            returns = loading[:, None] * factor[None, :] + rng.standard_normal((n_assets, length))
            rho = np.clip(np.atleast_2d(np.corrcoef(returns)), -1.0, 1.0)
        else:
            rho = _one_factor(n_assets, 0.6) if k < break_at else _loop(n_assets)
        matrix = [[f"{v:.8f}" for v in row] for row in rho]
        for i in range(n_assets):
            matrix[i][i] = "1.00000000"
        start, end = sessions[k * step], sessions[k * step + length - 1]
        fingerprint = hashlib.sha256(f"{seed}|{start}|{json.dumps(matrix)}".encode()).hexdigest()
        windows.append(
            {
                "start": start,
                "end": end,
                "n_obs": length,
                "fingerprint": fingerprint,
                "symbols": symbols,
                "matrix": matrix,
                "unavailable": [],
            }
        )
    document = {
        "meta": {
            "made_by": "services/risk/tests/support/correlations.py",
            "request": {
                "symbols": symbols,
                "rolling": {"length": length, "step": step, "start": FIRST, "end": sessions[-1]},
            },
        },
        "method": "pearson-adj-log-return",
        "method_version": 1,
        "min_observations": 20,
        "windows": windows,
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def blank_assets(path: Path, window: int, symbols: list[str], reason: str) -> None:
    """Makes every cell of ``symbols`` in one window undefined, diagonal included, as the market
    does for a constant series or too few observations, and lists them as unavailable."""
    document = json.loads(path.read_text(encoding="utf-8"))
    target = document["windows"][window]
    names: list[str] = target["symbols"]
    blank = {names.index(s) for s in symbols}
    for i in range(len(names)):
        for j in range(len(names)):
            if i in blank or j in blank:
                target["matrix"][i][j] = None
    target["unavailable"] = [
        {"row": names[i], "column": names[j], "reason": reason}
        for i in range(len(names))
        for j in range(i, len(names))
        if i in blank or j in blank
    ]
    path.write_text(json.dumps(document), encoding="utf-8")


def fingerprints(path: Path) -> list[str]:
    return [str(w["fingerprint"]) for w in json.loads(path.read_text(encoding="utf-8"))["windows"]]
