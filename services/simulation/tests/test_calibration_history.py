"""The history a calibration needs, checked at submit on the market calendar (B-FR-09, DL-046):
a window with fewer NYSE sessions than the model needs is a 422 ``insufficient_history`` before any
job is queued, and K5's own ``insufficient_history`` refusal keeps its code."""

import uuid
from datetime import date

import pytest

from qs_simulation.calibrations import (
    CalibrationRequest,
    check_fit,
    check_history,
    refusal_problem,
)
from qs_simulation.domain.calendar import sessions_between
from qs_simulation.domain.calibration import CalibrationRefused, FitResult, Model
from qs_template.errors import ServiceError

AAPL = uuid.UUID("8d0aba1d-1737-59a8-8b52-846d1791226f")


def request(start: str, end: str, model: Model = "gbm") -> CalibrationRequest:
    return CalibrationRequest(AAPL, model, date.fromisoformat(start), date.fromisoformat(end))


def test_sessions_are_counted_on_the_nyse_calendar() -> None:
    # 2020 had 253 sessions and 2021 had 252; New Year's Day and weekends are not sessions
    assert sessions_between(date(2020, 1, 1), date(2021, 12, 31)) == 505
    assert sessions_between(date(2024, 1, 2), date(2024, 1, 5)) == 4
    assert sessions_between(date(2024, 1, 6), date(2024, 1, 7)) == 0  # a weekend


def test_a_window_the_calendar_does_not_cover_is_left_to_the_job() -> None:
    assert sessions_between(date(1990, 1, 2), date(2020, 12, 31)) is None
    check_history(request("1990-01-02", "1990-02-01"))  # not refused on a guess


def test_sixty_sessions_are_refused_at_submit_with_a_readable_problem() -> None:
    # 2024-01-02 .. 2024-03-27 holds exactly 60 sessions (59 returns)
    assert sessions_between(date(2024, 1, 2), date(2024, 3, 27)) == 60
    with pytest.raises(ServiceError) as refused:
        check_history(request("2024-01-02", "2024-03-27"))
    problem = refused.value
    assert problem.status == 422
    assert problem.type == "urn:quantsim:problem:insufficient-history"
    assert problem.extra["code"] == "insufficient_history"
    assert problem.extra["sessions"] == 60 and problem.extra["required_sessions"] == 61
    assert "60 sessions" in problem.extra["reason"] and problem.detail == problem.extra["reason"]
    assert problem.extra["instrument_id"] == str(AAPL) and problem.extra["model"] == "gbm"


def test_fewer_than_sixty_sessions_are_refused_at_submit() -> None:
    with pytest.raises(ServiceError) as refused:
        check_history(request("2024-01-02", "2024-03-01"))
    assert refused.value.extra["code"] == "insufficient_history"
    assert refused.value.extra["sessions"] < 60


def test_sixty_one_sessions_pass_the_submit_check() -> None:
    assert sessions_between(date(2024, 1, 2), date(2024, 3, 28)) == 61
    check_history(request("2024-01-02", "2024-03-28"))
    check_history(request("2024-01-02", "2024-03-28", "ou"))


def test_merton_needs_the_history_its_fit_needs() -> None:
    with pytest.raises(ServiceError) as refused:
        check_history(request("2024-01-02", "2024-12-31", "merton"))  # 252 sessions
    assert refused.value.extra["required_sessions"] == 501
    check_history(request("2020-01-01", "2021-12-31", "merton"))  # 505 sessions


def test_k5s_short_history_refusal_keeps_its_code() -> None:
    short = FitResult(
        "merton", {}, {}, 0.0, 0.0, 299, False, "insufficient_history: Merton needs 500, got 299"
    )
    with pytest.raises(CalibrationRefused) as refused:
        check_fit(short)
    assert refused.value.code == "insufficient_history"
    assert refused.value.reason.startswith("insufficient_history:")


def test_any_other_k5_refusal_is_a_refused_fit_with_k5s_reason() -> None:
    walk = FitResult("ou", {}, {}, 0.0, 0.0, 299, False, "not_mean_reverting: ADF p = 0.41")
    with pytest.raises(CalibrationRefused) as refused:
        check_fit(walk)
    assert (refused.value.code, refused.value.reason) == (
        "fit_refused",
        "not_mean_reverting: ADF p = 0.41",
    )


def test_a_refused_read_is_a_422_problem_naming_the_calibration() -> None:
    calibration_id = uuid.uuid4()
    problem = refusal_problem(
        calibration_id,
        {
            "http_status": 422,
            "code": "fit_refused",
            "reason": "not_mean_reverting: ADF p = 0.41",
            "instrument_id": str(AAPL),
            "model": "ou",
        },
    )
    assert problem.status == 422 and problem.type == "urn:quantsim:problem:fit-refused"
    assert problem.detail == "not_mean_reverting: ADF p = 0.41"
    assert problem.extra == {
        "code": "fit_refused",
        "reason": "not_mean_reverting: ADF p = 0.41",
        "calibration_id": str(calibration_id),
        "instrument_id": str(AAPL),
        "model": "ou",
    }
