"""The whole TDA pipeline over a 40-name, 2015-2026 analysis fits the time budget (C-NFR-05)."""

import time
from collections.abc import Callable

from tests.tda.pipeline import correlation_windows, run


def test_550_windows_of_40_assets_in_under_120_seconds(
    record_testsuite_property: Callable[[str, object], None],
) -> None:
    windows = correlation_windows(n_windows=550, n_assets=40, seed=550)

    started = time.perf_counter()
    results, window_scores, window_transitions = run(windows)
    elapsed = time.perf_counter() - started

    assert len(results) == len(window_scores) == len(window_transitions) == 550
    # The time is printed and stored in reports/junit.xml for the chapter
    print(f"TDA pipeline: 550 windows of 40 assets in {elapsed:.2f} s")
    record_testsuite_property("tda_550_windows_of_40_assets_seconds", f"{elapsed:.2f}")
    assert elapsed < 120.0
