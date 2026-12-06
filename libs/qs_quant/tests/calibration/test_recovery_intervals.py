"""C-NFR-14: every recovery coverage carries its sample size and a 95% interval.

The Wilson interval is checked against statsmodels' implementation and against the score
equation it inverts; the report table is checked to carry hits / n and the interval, and to
read back exactly, so the stored report can be redrawn without refitting.
"""

from dataclasses import replace
from pathlib import Path

import pytest
from statsmodels.stats.proportion import proportion_confint
from studies import recovery_study

from tests.calibration import recovery
from tests.calibration.recovery import (
    Z_95,
    ParameterRecovery,
    parse_table,
    table,
    wilson_interval,
)

CASES = [(0, 10), (1, 10), (8, 10), (10, 10), (42, 50), (45, 50), (49, 50), (50, 50), (3, 7)]


@pytest.mark.parametrize(("hits", "n"), CASES)
def test_wilson_matches_statsmodels(hits: int, n: int) -> None:
    low, high = proportion_confint(hits, n, alpha=0.05, method="wilson")
    assert wilson_interval(hits, n) == pytest.approx((low, high), abs=1e-12)


@pytest.mark.parametrize(("hits", "n"), [c for c in CASES if 0 < c[0] < c[1]])
def test_wilson_bounds_solve_the_score_equation(hits: int, n: int) -> None:
    p = hits / n
    for bound in wilson_interval(hits, n):
        assert (p - bound) ** 2 == pytest.approx(Z_95**2 * bound * (1 - bound) / n, abs=1e-14)


def test_wilson_at_the_edges_and_known_values() -> None:
    # 50/50: the interval is [n / (n + z^2), 1], not the degenerate Wald [1, 1]
    low, high = wilson_interval(50, 50)
    assert high == 1.0
    assert low == pytest.approx(50 / (50 + Z_95**2), abs=1e-15)
    assert f"{low:.1%}" == "92.9%"
    assert wilson_interval(0, 10)[0] == 0.0
    low, high = wilson_interval(49, 50)
    assert (f"{low:.1%}", f"{high:.1%}") == ("89.5%", "99.6%")
    assert low < 49 / 50 < high


@pytest.mark.parametrize(("hits", "n"), [(-1, 10), (11, 10), (0, 0)])
def test_wilson_rejects_impossible_counts(hits: int, n: int) -> None:
    with pytest.raises(ValueError, match="hits"):
        wilson_interval(hits, n)


ROW = ParameterRecovery(
    model="ou",
    name="kappa",
    true=5.0,
    mean_estimate=5.526,
    mean_se=1.06,
    hits=46,
    replications=50,
    standardised_bias=0.5,
    required_coverage=0.85,
)


def test_the_table_shows_hits_n_and_the_interval() -> None:
    text = table([ROW], 50)
    assert "| Hits / n | 95% CI (Wilson) |" in text
    assert "| 92% | 46/50 | 81.2% to 96.8% | 85% |" in text


def test_the_table_reads_back_exactly() -> None:
    rows = [ROW, replace(ROW, name="theta", true=recovery.TRUTH["ou"]["theta"], hits=45)]
    assert parse_table(table(rows, 50)) == rows


OLD_TABLE = """
| Model | Parameter | True | Mean estimate | Mean SE | Coverage (+-2 SE, 50 reps) | Required | Standardised bias | Pass |
|---|---|---|---|---|---|---|---|---|
| gbm | mu | 0.08 | 0.08634 | 0.0632 | 98% | 85% | +0.10 | yes |
| merton | lam | 10 | 9.885 | 1.12 | 100% | 80% | -0.10 | yes |
"""  # noqa: E501


def test_an_earlier_table_without_hits_gives_them_exactly() -> None:
    gbm, lam = parse_table(OLD_TABLE)
    assert (gbm.hits, gbm.replications, gbm.mean_se) == (49, 50, 0.0632)
    assert (lam.hits, lam.required_coverage) == (50, 0.80)


def test_a_coverage_that_is_not_hits_over_n_is_refused() -> None:
    with pytest.raises(ValueError, match="not k/50"):
        parse_table(OLD_TABLE.replace("| 98% |", "| 97% |"))


def test_the_stored_report_redraws_without_refitting(monkeypatch: pytest.MonkeyPatch) -> None:
    def no_fit(*_: object) -> None:
        raise AssertionError("rerender must not fit")

    monkeypatch.setattr(recovery_study, "recover", no_fit)
    stored = Path(recovery_study.OUT).read_text(encoding="utf-8")
    redrawn = recovery_study.rerender(stored)
    rows = parse_table(redrawn)
    # Every guide parameter of the three models, each with n = 50 and an interval
    assert [(r.model, r.name) for r in rows] == [
        (model, name) for model, truth in recovery.TRUTH.items() for name in truth
    ]
    assert all(r.replications == 50 for r in rows)
    assert rows == parse_table(stored)
    assert redrawn.count(" to ") >= len(rows)
    assert recovery_study.rerender(redrawn) == redrawn
