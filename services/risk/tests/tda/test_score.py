"""The score: 0 to 100, or null with a reason (C-FR-13, maths half)."""

import math

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from qs_risk.domain.tda.score import Score, score_at, scores


def varied(n: int) -> list[float | None]:
    """L1 norms that vary, so the standard deviation is never zero."""
    return [1.0 + 0.1 * math.sin(i) for i in range(n)]


def test_short_history_gives_null_with_a_reason() -> None:
    # Step 5: the trailing period is ceil(252 / 5) = 51 windows
    result = scores(varied(60), 5, [None] * 60)
    assert result[:51] == [Score(None, "insufficient history")] * 51
    assert all(s.value is not None and s.reason is None for s in result[51:])


def test_too_few_non_skipped_earlier_windows_give_null_with_a_reason() -> None:
    # Window 51 has 51 earlier windows, but only 29 of them are not skipped (30 needed)
    skipped: list[str | None] = ["7 assets with a defined correlation, at least 8 needed"] * 22
    skipped += [None] * 30
    l1 = [None if s else v for s, v in zip(skipped, varied(52), strict=True)]
    result = scores(l1, 5, skipped)
    assert result[51] == Score(None, "insufficient history")


@given(
    st.lists(st.one_of(st.none(), st.floats(0.0, 5.0, allow_nan=False)), min_size=1, max_size=120),
    st.integers(1, 300),
)
@example([1.0, 1.0 + 1e-9] * 26 + [5.0], 5)  # z is huge: clipped at 50, so a score near 100
@example([1.0, 1.0 + 1e-9] * 26 + [0.0], 5)  # z is hugely negative: a score near 0
def test_scores_lie_between_0_and_100(l1: list[float | None], step: int) -> None:
    skipped = ["skipped" if v is None else None for v in l1]
    result = scores(l1, step, skipped)
    assert len(result) == len(l1)
    for score, reason in zip(result, skipped, strict=True):
        if score.value is None:
            assert score.reason is not None
        else:
            assert 0.0 <= score.value <= 100.0
            assert score.reason is None
        if reason is not None:
            assert score == Score(None, reason)


def nearly_flat_then(last: float) -> list[float | None]:
    """52 almost equal norms, then one far away: its z is huge."""
    l1: list[float | None] = [1.0, 1.0 + 1e-9] * 26
    return [*l1, last]


def test_huge_z_is_clipped() -> None:
    high = scores(nearly_flat_then(5.0), 5, [None] * 53)[52]
    low = scores(nearly_flat_then(0.0), 5, [None] * 53)[52]
    assert high.value == pytest.approx(100.0 / (1.0 + math.exp(-50.0)))
    assert low.value == pytest.approx(100.0 / (1.0 + math.exp(50.0)))


def test_no_variation_gives_null_with_a_reason() -> None:
    result = scores([2.0] * 60, 5, [None] * 60)
    assert result[51:] == [Score(None, "no variation in the trailing windows")] * 9


def test_skipped_windows_keep_their_reason() -> None:
    reason = "7 assets with a defined correlation, at least 8 needed"
    l1 = varied(60)
    l1[55] = None
    skipped: list[str | None] = [None] * 60
    skipped[55] = reason
    result = scores(l1, 5, skipped)
    assert result[55] == Score(None, reason)
    # The skipped window is left out of later windows' trailing periods
    assert result[56].value is not None


def test_step_10_scores_once_26_windows_exist() -> None:
    # M = ceil(252 / 10) = 26, so min(30, M) = 26
    result = scores(varied(30), 10, [None] * 30)
    assert result[25] == Score(None, "insufficient history")
    assert result[26].value is not None


def test_the_score_is_the_logistic_of_the_z_score() -> None:
    values = [1.0 + 0.1 * math.sin(i) for i in range(52)]
    history = values[:51]
    mean = sum(history) / 51
    sd = math.sqrt(sum((v - mean) ** 2 for v in history) / 50)
    z = (values[51] - mean) / sd
    l1: list[float | None] = list(values)
    assert scores(l1, 5, [None] * 52)[51].value == pytest.approx(100.0 / (1.0 + math.exp(-z)))


def test_one_earlier_window_is_not_enough_for_a_standard_deviation() -> None:
    # Step 252: the trailing period is 1 window, and one value has no sample deviation
    assert scores([1.0, 2.0, 3.0], 252, [None] * 3)[1:] == [Score(None, "insufficient history")] * 2


@pytest.mark.parametrize(
    ("l1", "step", "skipped", "message"),
    [
        ([1.0], 0, [None], "step"),
        ([1.0, 2.0], 5, [None], "one entry per window"),
        ([None], 5, [None], "finite L1"),
        ([float("inf")], 5, [None], "finite L1"),
    ],
)
def test_bad_score_inputs_are_refused(
    l1: list[float | None], step: int, skipped: list[str | None], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        scores(l1, step, skipped)


def test_one_window_scores_the_same_as_the_whole_series() -> None:
    l1 = varied(80)
    skipped: list[str | None] = [None] * 80
    for i in (10, 55, 70):
        l1[i] = None
        skipped[i] = "skipped"
    every = scores(l1, 5, skipped)
    assert [score_at(l1, 5, skipped, i) for i in range(80)] == every
    with pytest.raises(IndexError):
        score_at(l1, 5, skipped, 80)
