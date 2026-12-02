"""Regime transitions: flagged above mean + 2 sd of the 52 distances before (C-FR-14, maths
half)."""

import math

import pytest

from qs_risk.domain.tda.transition import Transition, transitions


def test_no_flag_in_the_first_52_windows() -> None:
    # Huge jumps early on are never flagged: there is no threshold yet
    distances: list[float | None] = [0.1] * 60
    distances[10] = distances[40] = 100.0
    result = transitions(distances)
    for entry in result[:52]:
        assert entry is not None
        assert entry.threshold is None
        assert not entry.flagged
    assert all(entry is not None and entry.threshold is not None for entry in result[52:])


def test_a_planted_change_is_flagged_within_2_windows() -> None:
    # d_i = 1.0 + 0.05 sin(i) for i = 1..69 (never flagged), then d_70 = 3.0
    distances: list[float | None] = [*(1.0 + 0.05 * math.sin(i) for i in range(1, 70)), 3.0]
    result = transitions(distances)
    flagged = [i + 1 for i, entry in enumerate(result) if entry is not None and entry.flagged]
    assert flagged == [70]


def test_the_threshold_is_mean_plus_two_sd_of_the_previous_52() -> None:
    values = [float(i % 7) for i in range(60)]
    previous = values[7:59]
    mean = sum(previous) / 52
    sd = math.sqrt(sum((d - mean) ** 2 for d in previous) / 51)
    distances: list[float | None] = list(values)
    entry = transitions(distances)[59]
    assert entry is not None
    assert entry.threshold is not None
    assert entry.threshold == pytest.approx(mean + 2 * sd)
    assert entry.flagged == (values[59] > entry.threshold)


def test_windows_without_a_distance_have_no_transition_and_are_left_out() -> None:
    distances: list[float | None] = [None] + [1.0 + 0.01 * (i % 3) for i in range(52)]
    distances += [None, 5.0]
    result = transitions(distances)
    assert result[0] is None
    assert result[53] is None
    # The two missing distances are left out: window 54 has exactly 52 earlier distances
    last = result[54]
    assert isinstance(last, Transition)
    assert last.distance == 5.0
    assert last.threshold is not None
    assert last.flagged


def test_the_lookback_must_allow_a_standard_deviation() -> None:
    with pytest.raises(ValueError, match="lookback"):
        transitions([1.0], lookback=1)
