"""The validation study (C16, C-FR-17) runs end to end on generated inputs, and recomputes
correlations by the market service's rule (C4)."""

import math
import re
import time
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from studies.tda_validation import (
    BASELINE,
    EVENTS,
    LENGTHS,
    STEPS,
    dump_returns,
    dump_windows,
    load_windows,
    main,
    returns_file,
    rolling_correlations,
    windows_file,
)

from qs_market.calendars import sessions
from qs_market.correlation import Observation, correlate, rolling_windows
from qs_risk.ports import CorrelationWindow

NAMES = [f"S{i:02d}" for i in range(10)]


def generated_returns(days: list[date], seed: int) -> np.ndarray:
    """One-factor daily returns with a calm and a stressed regime (Feb to Apr 2020)."""
    rng = np.random.default_rng(seed)
    loading = rng.uniform(0.3, 1.2, len(NAMES))
    stressed = np.array([date(2020, 2, 20) <= d <= date(2020, 4, 30) for d in days])
    scale = np.where(stressed, 3.0, 1.0)
    market = rng.standard_normal(len(days)) * scale * 0.01
    noise = rng.standard_normal((len(days), len(NAMES))) * 0.01
    returns: np.ndarray = market[:, None] * loading[None, :] + noise
    return returns


def write_inputs(data: Path) -> None:
    """The files of ``fetch_validation_inputs.py``, from generated returns, with the windows
    computed by the study's copy of C4's rule."""
    days = sessions("XNYS", date(2018, 7, 2), date(2020, 6, 30))
    values = generated_returns(days, seed=7)
    fetched = date(2026, 12, 5)
    for length in LENGTHS:
        for step in STEPS:
            windows = [
                CorrelationWindow(
                    start=days[i * step],
                    end=days[i * step + length - 1],
                    n_obs=length,
                    fingerprint=f"{length}-{step}-{i}",
                    symbols=tuple(NAMES),
                    matrix=rho,
                    reasons={},
                )
                for i, rho in enumerate(rolling_correlations(values, length, step))
            ]
            dump_windows(
                windows_file(data, length, step),
                windows,
                instrument_ids=NAMES,
                start=days[0],
                end=days[-1],
                length=length,
                step=step,
                fetched=fetched,
            )
    returns = {
        name: [(d, float(values[i, j])) for i, d in enumerate(days)] for j, name in enumerate(NAMES)
    }
    dump_returns(returns_file(data), returns, fetched=fetched)


def test_the_reduced_study_runs(tmp_path: Path) -> None:
    data, report, figures = tmp_path / "data", tmp_path / "report.md", tmp_path / "figures"
    write_inputs(data)
    saved = load_windows(windows_file(data, *BASELINE))
    assert saved[0].symbols == tuple(NAMES) and saved[0].matrix.shape == (10, 10)

    began = time.perf_counter()
    main(
        [
            *("--data", str(data), "--report", str(report), "--figures", str(figures)),
            *("--resamples", "10", "--subset", "8", "--permutations", "50"),
        ]
    )
    print(f"reduced study: {time.perf_counter() - began:.1f} s")

    text = report.read_text(encoding="utf-8")
    for heading in (
        "## 1. Sensitivity",
        "## 2. Bootstrap over the basket (10 baskets of 8 of 10)",
        "## 3. Event study",
        "## 4. Null models",
        "## Conclusion",
        "Gidea and Katz",
    ):
        assert heading in text
    lines = text.splitlines()
    settings = [line for line in lines if re.match(r"\| (\*\*)?\d+ / \d+", line)]
    assert len(settings) == len(LENGTHS) * len(STEPS)  # one sensitivity row per setting
    for name, _, _ in EVENTS:
        assert any(line.startswith(f"| {name} |") for line in lines)
    nulls = [line for line in lines if re.match(r"\| (each asset|dates) .*\| 50 \| \d+ \|$", line)]
    assert len(nulls) == 2  # both nulls, 50 permutations each
    # The windows were computed by the same rule, so the recomputation matches exactly
    assert "the largest difference from C4's correlations is 0.0e+00" in text
    for name in ("sensitivity", "bootstrap", "events", "null-models"):
        png = figures / f"tda-{name}.png"
        assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        assert f"](figures/tda-{name}.png)" in text


def test_the_correlations_follow_the_market_rule() -> None:
    """The study's NumPy copy of C4 gives C4's own numbers: inner join on sessions (a missing
    return drops the session for every name), null for a constant series, 8 decimals."""
    days = sessions("XNYS", date(2024, 1, 2), date(2024, 5, 31))[:90]
    rng = np.random.default_rng(3)
    values = rng.standard_normal((len(days), 6)) * 0.01
    values[:50, 4] = 0.0  # constant over the first windows
    values[12, 2] = math.nan  # one missing return
    ids = [f"id{j}" for j in range(6)]
    series = {
        ids[j]: {d: Observation(float(values[i, j]), "") for i, d in enumerate(days)}
        for j in range(6)
    }

    keep = np.all(np.isfinite(values), axis=1)
    shared = [d for d, k in zip(days, keep, strict=True) if k]
    expected = correlate(series, rolling_windows(shared, 40, 5))
    mine = rolling_correlations(values[keep], 40, 5)

    assert len(mine) == len(expected) > 5
    for rho, matrix in zip(mine, expected, strict=True):
        theirs = np.array(
            [[math.nan if v is None else float(v) for v in row] for row in matrix.values]
        )
        assert np.array_equal(np.isnan(rho), np.isnan(theirs))
        assert np.nanmax(np.abs(rho - theirs)) <= 1e-8 + 1e-12
    assert np.isnan(mine[0][4]).all() and not np.isnan(mine[-1]).any()


@pytest.mark.parametrize("bad", [7, 3])
def test_a_subset_below_eight_names_is_refused(bad: int, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["--data", str(tmp_path), "--subset", str(bad)])
