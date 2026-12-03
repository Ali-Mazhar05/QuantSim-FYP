"""The coverage report's arithmetic, on tiny fake answers from the market API (C-FR-18)."""

import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from studies.coverage_report import (
    Coverage,
    backfill_requests,
    expected_sessions,
    main,
    render,
    summarise,
    unknown,
)

# Five sessions: Mon 5 to Fri 9 January 2026
WEEK = [date(2026, 1, d) for d in (5, 6, 7, 8, 9)]


def bar(day: date, adj_close: str | None = "100.00") -> dict[str, Any]:
    return {"session_date": day.isoformat(), "close": "100.00", "adj_close": adj_close}


def test_a_missing_session_a_duplicate_and_a_missing_adjusted_close_are_counted() -> None:
    bars = [
        bar(WEEK[0]),
        bar(WEEK[1]),
        bar(WEEK[1]),  # the same session twice
        bar(WEEK[2], adj_close=None),  # no adjusted close
        bar(WEEK[4]),  # WEEK[3] is missing
        bar(date(2026, 1, 12)),  # after the window: not counted
    ]
    gaps = [{"session_date": "2026-01-08"}, {"session_date": "2025-12-01"}]

    row = summarise("AAPL", WEEK, bars, gaps)

    assert (row.expected, row.present) == (5, 4)
    assert row.percent == pytest.approx(80.0)
    assert row.missing == (date(2026, 1, 8),)
    assert row.duplicates == 1
    assert row.missing_adjusted == 1
    assert (row.first, row.last) == (WEEK[0], WEEK[4])
    assert row.open_gaps == 1  # only the gap inside the window
    assert not row.passed


def test_a_complete_symbol_passes_and_98_percent_is_the_line() -> None:
    assert summarise("MSFT", WEEK, [bar(d) for d in WEEK], []).passed
    days = [date.fromordinal(date(2026, 1, 5).toordinal() + i) for i in range(50)]
    assert summarise("X", days, [bar(d) for d in days[:49]], []).passed  # 98.0%
    assert not summarise("X", days, [bar(d) for d in days[:48]], []).passed  # 96.0%


def test_a_duplicate_or_a_missing_adjusted_close_fails_a_full_symbol() -> None:
    assert not summarise("A", WEEK, [*(bar(d) for d in WEEK), bar(WEEK[0])], []).passed
    assert not summarise("B", WEEK, [*(bar(d) for d in WEEK[:4]), bar(WEEK[4], None)], []).passed


def test_expected_sessions_skip_holidays_and_sessions_not_yet_closed() -> None:
    # 1 January 2026 is a holiday; at noon UTC on Friday 9 January that session is still open
    now = datetime(2026, 1, 9, 12, 0, tzinfo=UTC)
    assert expected_sessions(date(2025, 12, 31), date(2026, 1, 31), now) == [
        date(2025, 12, 31),
        date(2026, 1, 2),
        *WEEK[:4],
    ]


def test_backfills_group_3_symbols_from_the_first_to_the_last_missing_session() -> None:
    def failing(symbol: str, missing: tuple[date, ...]) -> Coverage:
        return Coverage(symbol, 100, 90, 0, 0, WEEK[0], WEEK[-1], 0, missing)

    rows = [
        failing("A", (date(2016, 3, 1),)),
        failing("B", (date(2015, 1, 2), date(2015, 1, 5))),
        Coverage("OK", 5, 5, 0, 0, WEEK[0], WEEK[-1], 0, ()),
        failing("C", (date(2020, 6, 1),)),
        failing("D", (date(2024, 2, 1),)),
        Coverage("E", 5, 5, 1, 0, WEEK[0], WEEK[-1], 0, ()),  # complete, one bar to fetch again
        unknown("ZZZ", WEEK),
    ]

    assert backfill_requests(rows) == [
        {
            "mode": "backfill",
            "symbols": ["A", "B", "C"],
            "start": "2015-01-02",
            "end": "2020-06-01",
        },
        {"mode": "backfill", "symbols": ["D", "E"], "start": "2024-02-01", "end": "2026-01-09"},
    ]


def test_the_report_has_the_table_and_totals_and_no_url() -> None:
    universe = {"name": "tda-40", "start": "2026-01-05", "end": "2026-01-09", "symbols": []}
    rows = [summarise("AAPL", WEEK, [bar(d) for d in WEEK], []), unknown("ZZZ", WEEK)]

    text = render("dev", date(2026, 12, 3), universe, rows)

    assert text.startswith("# Data coverage: DEV")
    assert "Generated 2026-12-03" in text
    assert "| AAPL | 5 | 5 | 100.00% | 0 | 0 | 2026-01-05 | 2026-01-09 | 0 | pass |" in text
    assert "| ZZZ | 5 | 0 | 0.00% |" in text and "not in the market service" in text
    assert "**Totals:** 1 of 2 names pass. 5 of 10 expected sessions present (50.00%)." in text
    assert "http" not in text


class FakeMarket:
    """A market and platform API with two instruments, paging AAPL's bars two at a time."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/api/platform/auth/login":
            assert json.loads(request.content) == {"username": "test.analyst", "password": "secret"}
            return httpx.Response(200, json={"access_token": "token-1"})
        assert request.headers["Authorization"] == "Bearer token-1"
        if path == "/api/market/instruments":
            return httpx.Response(
                200, json=[{"symbol": "AAPL", "id": "a"}, {"symbol": "KO", "id": "k"}]
            )
        if path == "/api/market/instruments/a/bars":
            pages = {None: (WEEK[:2], "2026-01-06"), "2026-01-06": (WEEK[2:4], "2026-01-08")}
            days, cursor = pages.get(request.url.params.get("cursor"), (WEEK[4:], None))
            return httpx.Response(
                200, json={"items": [bar(d) for d in days], "next_cursor": cursor}
            )
        if path == "/api/market/instruments/k/bars":
            return httpx.Response(200, json={"items": [bar(WEEK[0])], "next_cursor": None})
        if path.endswith("/gaps"):
            assert request.url.params["status"] == "open"
            return httpx.Response(200, json=[])
        return httpx.Response(404)


def test_the_script_signs_in_pages_through_bars_and_writes_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    universe = tmp_path / "universe.json"
    universe.write_text(
        json.dumps(
            {
                "name": "t",
                "symbols": ["AAPL", "KO", "ZZZ"],
                "start": "2026-01-05",
                "end": "2026-01-09",
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("QS_USERNAME", "test.analyst")
    monkeypatch.setenv("QS_PASSWORD", "secret")
    market = FakeMarket()

    status = main(
        [
            "--env",
            "dev",
            "--base-url",
            "https://tunnel.example",
            "--universe",
            str(universe),
            "--out",
            str(tmp_path),
        ],
        transport=httpx.MockTransport(market),
    )

    assert status == 1  # KO and ZZZ fail
    report = (tmp_path / "data-coverage-dev.md").read_text(encoding="utf-8")
    assert "| AAPL | 5 | 5 | 100.00% |" in report
    assert "| KO | 5 | 1 | 20.00% |" in report
    assert "tunnel.example" not in report and "secret" not in report
    out = capsys.readouterr().out
    assert "secret" not in out and "token-1" not in out
    body = {"mode": "backfill", "symbols": ["KO"], "start": "2026-01-06", "end": "2026-01-09"}
    assert f"backfill (not sent): {json.dumps(body)}" in out
    assert "ZZZ: not listed by the market service" in out
    # AAPL's five bars came in three pages, each with the window and the page size
    aapl = [r for r in market.requests if r.url.path.endswith("/a/bars")]
    assert [r.url.params.get("cursor") for r in aapl] == [None, "2026-01-06", "2026-01-08"]
    assert all(
        r.url.params["limit"] == "2000" and r.url.params["from"] == "2026-01-05" for r in aapl
    )
    # Nothing was sent to start a run
    assert not any(r.method == "POST" and "ingestion" in r.url.path for r in market.requests)


def test_the_script_needs_credentials(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("QS_USERNAME", raising=False)
    monkeypatch.delenv("QS_PASSWORD", raising=False)
    with pytest.raises(SystemExit, match="QS_USERNAME"):
        main(["--env", "dev", "--base-url", "https://x", "--universe", str(tmp_path / "u.json")])
