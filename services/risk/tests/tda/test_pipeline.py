"""Every stage gives bit-identical output on the same input (C-NFR-03)."""

import numpy as np

from tests.tda.pipeline import correlation_windows, run


def test_the_pipeline_is_bit_identical_on_repeat() -> None:
    windows = correlation_windows(n_windows=70, n_assets=12, seed=7)
    first_windows, first_scores, first_transitions = run(windows)
    second_windows, second_scores, second_transitions = run(windows)

    for a, b in zip(first_windows, second_windows, strict=True):
        for name in ("distance", "h0", "h1", "beta0", "beta1", "levels"):
            assert np.array_equal(getattr(a, name), getattr(b, name)), name
        assert (a.l1, a.l2) == (b.l1, b.l2)
    assert first_scores == second_scores
    assert first_transitions == second_transitions
    # The run is long enough to reach real scores and thresholds
    assert any(s.value is not None for s in first_scores)
    assert any(t is not None and t.threshold is not None for t in first_transitions)
