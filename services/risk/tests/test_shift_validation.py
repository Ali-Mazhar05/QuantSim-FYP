"""The pre-registered test of the regime-shift score (ADR 07 D11, C-FR-24) runs end to end on
generated inputs, and its partial correlation and verdict follow D11's rule."""

import math
from datetime import date
from pathlib import Path

import numpy as np
import pytest
from studies.shift_validation import (
    CONTRADICTS,
    INCONCLUSIVE,
    SUPPORTS,
    main,
    partial_rows,
    verdict,
)
from studies.tda_validation import (
    BASELINE,
    Estimate,
    dump_returns,
    dump_windows,
    returns_file,
    rolling_correlations,
    windows_file,
)

from qs_market.calendars import sessions
from qs_risk.ports import CorrelationWindow

NAMES = [f"S{i:02d}" for i in range(10)]


def write_inputs(data: Path) -> None:
    """The 60 / 5 windows and the returns, from one-factor returns with a stressed spell."""
    days = sessions("XNYS", date(2017, 1, 3), date(2020, 6, 30))
    rng = np.random.default_rng(11)
    loading = rng.uniform(0.3, 1.2, len(NAMES))
    stressed = np.array([date(2020, 2, 20) <= d <= date(2020, 4, 30) for d in days])
    market = rng.standard_normal(len(days)) * np.where(stressed, 3.0, 1.0) * 0.01
    values = (
        market[:, None] * loading[None, :] + rng.standard_normal((len(days), len(NAMES))) * 0.01
    )
    length, step = BASELINE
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
    fetched = date(2026, 12, 5)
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


def test_the_study_runs_and_reports_both_scales(tmp_path: Path) -> None:
    data, report, figures = tmp_path / "data", tmp_path / "out" / "shift.md", tmp_path / "fig"
    write_inputs(data)
    args = ["--data", str(data), "--report", str(report), "--figures", str(figures)]
    assert main([*args, "--block-resamples", "50"]) == 0
    text = report.read_text(encoding="utf-8")
    assert "## Primary" in text and "## Secondary" in text
    assert "| the default ε (" in text and "| ε = 2 (2.000) |" in text
    assert sum(text.count(f"| {v} |") for v in (SUPPORTS, CONTRADICTS, INCONCLUSIVE)) == 2
    assert "[-, -]" not in text  # long enough for the bootstrap to give an interval
    assert (figures / "tda-regime-shift.png").stat().st_size > 0
    # the same inputs give the same report: one seeded generator, drawn in a fixed order
    again = report.with_name("again.md")
    assert main([*args[:2], "--report", str(again), *args[4:], "--block-resamples", "50"]) == 0

    def lines(path: Path) -> list[str]:
        text = path.read_text(encoding="utf-8")
        return [line for line in text.splitlines() if not line.startswith("Computed in")]

    assert lines(report) == lines(again)


def test_the_partial_correlation_removes_what_the_control_explains() -> None:
    rng = np.random.default_rng(3)
    z = rng.standard_normal(400)
    x = z + 0.1 * rng.standard_normal(400)
    y = z + 0.1 * rng.standard_normal(400)
    # x and y agree only through z: strongly correlated, but not once z is held fixed
    assert float(partial_rows(x, y, rng.standard_normal(400))) > 0.9
    assert abs(float(partial_rows(x, y, z))) < 0.15


@pytest.mark.parametrize(
    ("low", "high", "expected"),
    [
        (0.05, 0.3, SUPPORTS),
        (-0.3, -0.02, CONTRADICTS),
        (-0.1, 0.2, INCONCLUSIVE),
        (math.nan, math.nan, INCONCLUSIVE),
    ],
)
def test_the_verdict_is_d11s_rule(low: float, high: float, expected: str) -> None:
    assert verdict(Estimate(0.0, low, high, 100)) == expected
