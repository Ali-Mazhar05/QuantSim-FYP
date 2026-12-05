"""The C22 planted-fault dataset (C-FR-20): the file is a Tiingo response the market service
parses, each of the eight faults of the market service's real-data test sits at its session and
nothing else is touched, the market's cleaning gate catches each by its own rule, and the
comparison script stores and compares a run report. Once Ali's DEV run has written
``expected-report.json``, it must hold exactly the eight outcomes."""

import ast
import copy
import json
from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from functools import cache
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from studies.c22 import compare
from studies.c22.make_dataset import (
    AT,
    OUT,
    REPO,
    Records,
    apply_fault,
    clean_records,
    main,
    planted,
    session_days,
)

from qs_market.cleaning import GateResult, run_gate
from qs_market.pipeline.runner import jsonable
from qs_market.vendor.tiingo import parse_prices

MARKET_TEST = REPO / "services/market/tests/realdata/test_faults_in_real_data.py"
OUTLIER_LOG_RETURN = 0.405  # the value Ali's command sets, QS_INGEST_OUTLIER_LOG_RETURN


def market_tree() -> ast.Module:
    return ast.parse(MARKET_TEST.read_text(encoding="utf-8"))


def market_expected() -> dict[str, tuple[str, str | None, bool]]:
    """The ``EXPECTED`` table of the market service's test: fault -> (outcome, rule, loses bar)."""
    for node in market_tree().body:
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "EXPECTED":
            table: dict[str, tuple[str, str | None, bool]] = ast.literal_eval(node.value)
            return table
    raise AssertionError("EXPECTED is not in the market service's test")


def saturday_after(day: str) -> str:
    saturday = date.fromisoformat(day)
    while saturday.weekday() != 5:
        saturday += timedelta(days=1)
    return saturday.isoformat()


def file_rows() -> Records:
    return copy.deepcopy(_parsed())


@cache
def _parsed() -> Records:
    return parse_prices(OUT.read_bytes())


def by_day(rows: Records) -> dict[str, Records]:
    grouped: dict[str, Records] = defaultdict(list)
    for row in rows:
        grouped[str(row["date"])].append(row)
    return grouped


@cache
def gate() -> GateResult:
    days = session_days()
    return run_gate(
        file_rows(),
        calendar="XNYS",
        window_start=days[0],
        window_end=days[-1],
        as_of=datetime(2026, 1, 1, tzinfo=UTC),
        previous_close=None,
        outlier_log_return=OUTLIER_LOG_RETURN,
        outlier_policy="flag",
    )


def check_eight_outcomes(stored: dict[str, Any]) -> None:
    """``stored`` (an expected report) holds exactly the eight outcomes of ``EXPECTED``."""
    run = stored["run"]
    (item,) = run["items"]
    assert run["status"] == item["status"] == "succeeded"
    assert item["symbol"] == "QSFLT"
    report = item["report"]
    gaps = set(report["gaps"])
    rejected: dict[str, list[list[str]]] = defaultdict(list)
    for bar in stored["rejected"]:
        rejected[bar["session_date"]].append(bar["rules"])
    days = [d.isoformat() for d in session_days()]

    caught: set[str] = set()
    for fault, (kind, rule, loses_bar) in market_expected().items():
        day = days[AT[fault]]
        key = saturday_after(day) if fault == "weekend_date" else day
        if kind == "rejected":
            assert rejected[key] and all(rules == [rule] for rules in rejected[key]), fault
            caught.add(key)
        elif kind == "flagged":
            assert report["flagged"].get(rule, 0) >= 1 and key not in rejected, fault
        elif kind == "deduplicated":
            assert report["duplicates_removed"] == 1 and key not in rejected, fault
        else:
            assert key not in rejected, fault
        assert (day in gaps) is loses_bar, f"{fault}: gap reporting is wrong"

    # Nothing else: no other rejection, no other gap, no other flag. The session after the jump
    # returns to the path, so its close moves as far and is flagged as an outlier too.
    assert set(rejected) == caught
    lost = {days[AT[f]] for f, (_, _, loses_bar) in market_expected().items() if loses_bar}
    assert gaps == lost
    assert report["flagged"] == {"outlier": 2, "zero_volume": 1}
    assert report == {**gate().report, "window": [days[0], days[-1]]}


# The dataset


def test_the_file_parses_as_a_tiingo_response() -> None:
    rows = file_rows()
    assert rows == planted(clean_records(session_days()))
    assert len(rows) == 600 + 2 - 1  # two twins added, one session removed
    assert all(None not in row.values() for row in rows)
    assert [row["date"] for row in rows] == sorted(row["date"] for row in rows)


def test_the_script_writes_the_committed_file(
    tmp_path: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "QSFLT.json"
    assert main(["--out", str(out)]) == 0
    # a Windows checkout (core.autocrlf) may hold the committed file with CRLF endings
    assert out.read_bytes() == OUT.read_bytes().replace(b"\r\n", b"\n")
    days = session_days()
    assert capsys.readouterr().out.strip() == days[-1].isoformat()
    assert len(days) == 600 and days[0] == date(2022, 1, 3)


def test_the_faults_are_planted_by_the_market_rules() -> None:
    """The copy of ``apply_fault`` is the market test's own, and covers its eight faults."""
    theirs = next(
        n for n in market_tree().body if isinstance(n, ast.FunctionDef) and n.name == "apply_fault"
    )
    mine = ast.parse(
        (REPO / "services/risk/studies/c22/make_dataset.py").read_text(encoding="utf-8")
    )
    copied = next(
        n for n in mine.body if isinstance(n, ast.FunctionDef) and n.name == "apply_fault"
    )
    assert ast.dump(copied) == ast.dump(theirs)
    assert set(AT) == set(market_expected())
    assert sorted(AT.values()) == [50, 110, 170, 230, 290, 350, 410, 470]
    assert max(AT, key=AT.__getitem__) == "missing_session"


@pytest.mark.parametrize("fault", sorted(AT))
def test_each_fault_is_at_its_session(fault: str) -> None:
    days = session_days()
    clean = clean_records(days)
    rows = by_day(file_rows())
    base = clean[AT[fault]]
    day = days[AT[fault]].isoformat()
    jump = base["close"] * Decimal("1.6")
    expected = {
        "negative_price": [{**base, "open": Decimal("-5")}],
        "low_above_high": [{**base, "low": base["high"] + 1}],
        "weekend_date": [],
        "identical_duplicate": [base, base],
        "conflicting_duplicate": [
            base,
            {**base, "close": base["close"] + Decimal("0.5"), "high": base["high"] + 1},
        ],
        "price_jump": [{**base, "close": jump, "high": jump}],
        "zero_volume": [{**base, "volume": Decimal("0")}],
        "missing_session": [],
    }
    assert rows.get(day, []) == expected[fault]
    if fault == "weekend_date":
        saturday = saturday_after(day)
        assert rows[saturday] == [{**base, "date": saturday}]
    # and the fault is the one apply_fault plants
    work = copy.deepcopy(clean)
    assert apply_fault(work, fault, clean) == day


def test_no_other_session_is_touched() -> None:
    days = session_days()
    clean = clean_records(days)
    rows = by_day(file_rows())
    faulty = {days[i].isoformat() for i in AT.values()}
    weekend = saturday_after(days[AT["weekend_date"]].isoformat())
    for i, day in enumerate(days):
        if day.isoformat() not in faulty:
            assert rows[day.isoformat()] == [clean[i]], day
    assert set(rows) == ({d.isoformat() for d in days} | {weekend}) - {
        days[AT[f]].isoformat() for f in ("weekend_date", "missing_session")
    }


def test_the_market_gate_catches_each_fault_by_its_own_rule() -> None:
    result = gate()
    days = [d.isoformat() for d in session_days()]
    flags = {b.session_date.isoformat(): b.flags for b in result.clean if b.flags}
    after_jump = days[AT["price_jump"] + 1]
    assert flags == {
        days[AT["price_jump"]]: ("outlier",),
        after_jump: ("outlier",),
        days[AT["zero_volume"]]: ("zero_volume",),
    }
    rejected = sorted((str(r.session_date), r.rules) for r in result.rejected)
    assert rejected == sorted(
        [
            (days[AT["negative_price"]], ("non_positive_price",)),
            (days[AT["low_above_high"]], ("ohlc_order",)),
            (saturday_after(days[AT["weekend_date"]]), ("non_trading_day",)),
            (days[AT["conflicting_duplicate"]], ("duplicate_conflict",)),
            (days[AT["conflicting_duplicate"]], ("duplicate_conflict",)),
        ]
    )
    report = result.report
    assert (report["received"], report["duplicates_removed"], report["corrected"]) == (601, 1, 1)
    accounted = len(result.clean) + len(result.rejected) + report["duplicates_removed"]
    assert accounted == report["received"]
    check_eight_outcomes(compare.stripped(MarketApi().stored()))


def test_the_expected_report_holds_the_eight_outcomes() -> None:
    if not compare.EXPECTED.is_file():
        pytest.skip("expected-report.json comes from Ali's DEV run (task 13, step 4)")
    check_eight_outcomes(json.loads(compare.EXPECTED.read_bytes()))


# The comparison


class MarketApi:
    """Sign-in and the two ingestion-run routes, answering for one run of the dataset as the
    market service would record it: the gate's report, its rejected bars and fresh ids."""

    def __init__(self, status: str = "succeeded") -> None:
        self.run_id = uuid4()
        self.instrument_id = uuid4()
        self.rejected_pages = 0
        result = copy.deepcopy(gate())
        days = session_days()
        first, last = days[0].isoformat(), days[-1].isoformat()
        stamp = datetime.now(UTC).isoformat()
        counters = {
            "received": 601,
            "passed_untouched": 594,
            "corrected": 1,
            "duplicates_removed": 1,
            "rejected": 5,
            "new_bars": 595,
            "revised": 0,
            "gaps_opened": 5,
            "gaps_resolved": 0,
        }
        self.detail: dict[str, Any] = {
            "id": str(self.run_id),
            "mode": "backfill",
            "status": status,
            "vendor": "fixture",
            "requested_by": "cli",
            "window_start": first,
            "window_end": last,
            "instrument_ids": [str(self.instrument_id)],
            "created_at": stamp,
            "started_at": stamp,
            "finished_at": stamp,
            "ruleset_version": result.report["ruleset_version"],
            "error": None,
            "report": {
                "ruleset_version": result.report["ruleset_version"],
                **counters,
                "by_rule": result.report["by_rule"],
                "flagged": result.report["flagged"],
                "gaps": 5,
                "instruments": {"succeeded": 1},
            },
            "items": [
                {
                    "instrument_id": str(self.instrument_id),
                    "symbol": "QSFLT",
                    "status": "succeeded",
                    **counters,
                    "error": None,
                    "report": {**result.report, "window": [first, last]},
                }
            ],
        }
        self.detail = json.loads(json.dumps(self.detail))  # no shared parts, as on the wire
        self.rejected: list[dict[str, Any]] = [
            {
                "id": 1000 + k,
                "instrument_id": str(self.instrument_id),
                "symbol": "QSFLT",
                "session_date": None if r.session_date is None else r.session_date.isoformat(),
                "rules": list(r.rules),
                "payload": jsonable(r.payload),
                "rejected_at": stamp,
            }
            for k, r in enumerate(sorted(result.rejected, key=lambda r: str(r.session_date)))
        ]

    def stored(self) -> dict[str, Any]:
        return {"run": self.detail, "rejected": self.rejected}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/platform/auth/login":
            assert json.loads(request.content) == {"username": "test.admin", "password": "pw"}
            return httpx.Response(200, json={"access_token": "token"})
        assert request.headers["Authorization"] == "Bearer token"
        run = f"/api/market/ingestion-runs/{self.run_id}"
        if path == run:
            return httpx.Response(200, json=self.detail)
        if path == f"{run}/rejected":
            self.rejected_pages += 1
            limit = int(request.url.params["limit"])
            offset = int(request.url.params["offset"])
            items = self.rejected[offset : offset + limit]
            return httpx.Response(
                200,
                json={
                    "total": len(self.rejected),
                    "limit": limit,
                    "offset": offset,
                    "items": items,
                },
            )
        return httpx.Response(404, json={"title": "Not Found"})


@pytest.fixture
def expected_file(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(compare, "EXPECTED", tmp_path / "expected-report.json")
    monkeypatch.setattr(compare, "PAGE", 2)
    monkeypatch.setenv("QS_USERNAME", "test.admin")
    monkeypatch.setenv("QS_PASSWORD", "pw")
    return compare.EXPECTED


def keys_in(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | {k for v in value.values() for k in keys_in(v)}
    if isinstance(value, list):
        return {k for v in value for k in keys_in(v)}
    return set()


def run_compare(api: MarketApi, *extra: str) -> int:
    argv = ["--base-url", "http://env.test/", "--run", str(api.run_id), *extra]
    return compare.main(argv, transport=httpx.MockTransport(api))


def test_the_comparison_writes_the_report_then_finds_no_difference(
    expected_file: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    dev = MarketApi()
    assert run_compare(dev, "--write-expected") == 0
    assert dev.rejected_pages == 3  # five bars, two per page
    stored = json.loads(expected_file.read_bytes())
    assert not keys_in(stored) & compare.IGNORED
    assert len(stored["rejected"]) == 5
    check_eight_outcomes(stored)
    assert f"wrote {expected_file.as_posix()}" in capsys.readouterr().out

    test = MarketApi()  # another environment: other ids and timestamps
    assert test.run_id != dev.run_id
    assert run_compare(test) == 0
    assert capsys.readouterr().out.strip().endswith("0 differences")


def test_the_comparison_prints_every_difference(
    expected_file: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_compare(MarketApi(), "--write-expected") == 0
    capsys.readouterr()
    test = MarketApi()
    test.detail["items"][0]["report"]["flagged"]["outlier"] = 1
    test.detail["items"][0]["new_bars"] = 0
    dropped = test.rejected.pop()

    assert run_compare(test) == 1
    lines = capsys.readouterr().out.strip().splitlines()
    assert lines == [
        "rejected[4]: expected "
        + json.dumps(compare.stripped(dropped), sort_keys=True)
        + ", missing",
        "run.items[0].new_bars: expected 595, got 0",
        "run.items[0].report.flagged.outlier: expected 2, got 1",
        "3 differences",
    ]


def test_the_comparison_refuses_to_store_a_failed_run(
    expected_file: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_compare(MarketApi(status="failed"), "--write-expected") == 1
    assert not expected_file.exists()
    assert "the run is failed" in capsys.readouterr().err


def test_the_comparison_needs_the_expected_report(expected_file: Any) -> None:
    with pytest.raises(SystemExit, match="run with --write-expected first"):
        run_compare(MarketApi())


def test_the_comparison_needs_the_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QS_USERNAME", raising=False)
    monkeypatch.delenv("QS_PASSWORD", raising=False)
    with pytest.raises(SystemExit, match="set QS_USERNAME and QS_PASSWORD"):
        compare.main(["--base-url", "http://env.test", "--run", str(UUID(int=1))])
