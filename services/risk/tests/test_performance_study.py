"""The performance study (C23, C-FR-21) against a stand-in DEV: every claim is measured, a 409
is left out of the timing, a claim that cannot be measured says why, the report has one row
per claim with n, p50, p95, the interval, the host and the build, and a resumed study keeps
what was measured."""

import json
import re
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
from studies import performance
from studies.performance import (
    CLAIMS,
    bootstrap_interval,
    main,
    percentile,
)

UNIVERSE = json.loads(performance.UNIVERSE.read_text(encoding="utf-8"))["symbols"]
WINDOWS = 30


class FakeDev:
    """The routes the study calls. A job answers "running" to its first poll and then ends;
    the first load submit answers 409; the first token expires once."""

    def __init__(self, *, simulation_down: bool = False) -> None:
        self.simulation_down = simulation_down
        self.calls: list[str] = []
        self.polled: set[str] = set()
        self.counter = 0
        self.sign_ins = 0
        self.expired = False
        self.portfolios: list[dict[str, Any]] = []
        self.strategies: list[dict[str, Any]] = []
        self.analyses = 0
        self.mc_runs = 0
        self.calibrations_made = 0
        self.load_submits = 0

    def new_id(self) -> str:
        self.counter += 1
        return f"00000000-0000-4000-8000-{self.counter:012d}"

    def ended(self, path: str, done: dict[str, Any]) -> httpx.Response:
        if path not in self.polled:
            self.polled.add(path)
            return httpx.Response(200, json={"status": "running"})
        return httpx.Response(200, json=done)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.calls.append(f"{method} {path}")
        if path == "/api/platform/auth/login":
            assert json.loads(request.content) == {"username": "test.admin", "password": "pw"}
            self.sign_ins += 1
            return httpx.Response(200, json={"access_token": f"token-{self.sign_ins}"})
        if path.endswith("/health"):
            service = path.split("/")[2]
            return httpx.Response(200, json={"status": "ok", "content_hash": f"{service}-hash"})
        token = request.headers.get("Authorization", "")
        if not token.startswith("Bearer token-"):
            return httpx.Response(401)
        if path.startswith("/api/trading/portfolios/") and not self.expired:
            self.expired = True  # the token "expires" once, mid-study
            return httpx.Response(401)
        if path == "/api/market/instruments":
            return httpx.Response(200, json=[{"symbol": s, "id": f"id-{s}"} for s in UNIVERSE])
        if path.startswith("/api/trading"):
            return self.trading(request, method, path)
        if path.startswith("/api/simulation"):
            return self.simulation(request, method, path)
        if path.startswith("/api/risk/tda"):
            return self.tda(request, method, path)
        return httpx.Response(404)

    def trading(self, request: httpx.Request, method: str, path: str) -> httpx.Response:
        if path == "/api/trading/strategies":
            if method == "GET":
                return httpx.Response(200, json=self.strategies)
            strategy = {**json.loads(request.content), "id": self.new_id()}
            self.strategies.append(strategy)
            return httpx.Response(201, json=strategy)
        if path == "/api/trading/portfolios":
            if method == "GET":
                return httpx.Response(200, json=self.portfolios)
            portfolio = {**json.loads(request.content), "id": self.new_id()}
            self.portfolios.append(portfolio)
            return httpx.Response(201, json=portfolio)
        if method == "POST" and path.endswith("/runs"):
            assert request.headers["Idempotency-Key"]
            pid = path.split("/")[4]
            name = next(p["name"] for p in self.portfolios if p["id"] == pid)
            if name.startswith("live check load"):
                self.load_submits += 1
                if self.load_submits == 1:
                    return httpx.Response(409, json={"title": "Run in progress"})
            return httpx.Response(202, json={"job_id": self.new_id(), "created": True})
        if "/runs/" in path:
            return self.ended(path, {"status": "succeeded"})
        return httpx.Response(200, json={})  # a projection read

    def simulation(self, request: httpx.Request, method: str, path: str) -> httpx.Response:
        if self.simulation_down:
            return httpx.Response(503, json={"title": "Simulation is not available"})
        if path == "/api/simulation/calibrations":
            if method == "GET":
                # AAPL has no stored fit, so the study makes one
                if request.url.params["instrument"] == "id-AAPL":
                    return httpx.Response(200, json={"items": [], "next_cursor": None})
                return httpx.Response(200, json={"items": [{"id": self.new_id()}]})
            self.calibrations_made += 1
            return httpx.Response(202, json={"id": self.new_id(), "status": "queued"})
        if path.startswith("/api/simulation/calibrations/"):
            return self.ended(path, {"status": "succeeded", "calibration": {"converged": True}})
        if path == "/api/simulation/runs":
            body = json.loads(request.content)
            assert (body["n_paths"], body["n_steps"], len(body["instruments"])) == (10_000, 252, 5)
            self.mc_runs += 1
            return httpx.Response(202, json={"id": self.new_id(), "status": "queued"})
        return self.ended(path, {"status": "completed", "storage_mode": "quantiles"})

    def tda(self, request: httpx.Request, method: str, path: str) -> httpx.Response:
        if path == "/api/risk/tda/analyses":
            body = json.loads(request.content)
            assert len(body["instrument_ids"]) == 40 and body["window_length"] == 60
            self.analyses += 1
            return httpx.Response(202, json={"id": self.new_id(), "job_id": self.new_id()})
        if path.endswith("/windows"):
            items = [
                {
                    "id": i,
                    "seq": i,
                    "start": f"2026-01-{i % 28 + 1:02d}",
                    "end": f"2026-03-{i % 28 + 1:02d}",
                    "skipped_reason": None,
                }
                for i in range(1, WINDOWS + 1)
            ]
            if request.url.params.get("cursor") is None:
                return httpx.Response(200, json={"items": items[:20], "next_cursor": "20"})
            return httpx.Response(200, json={"items": items[20:], "next_cursor": None})
        if path.endswith("/scores") or "/windows/" in path:
            return httpx.Response(200, json=[])
        return self.ended(path, {"status": "succeeded", "windows_total": WINDOWS})


def argv(tmp_path: Path, *extra: str) -> list[str]:
    return [
        *("--base-url", "http://dev.test/", "--build", "#160"),
        *("--cpu", "Test CPU 9000", "--cores", "8 (16 threads)", "--ram", "32 GB"),
        *("--os", "Ubuntu 24.04", "--repetitions", "4", "--tda-repetitions", "2"),
        *("--resamples", "50", "--poll", "0"),
        *("--report", str(tmp_path / "performance.md"), "--samples", str(tmp_path / "s.json")),
        *extra,
    ]


@pytest.fixture(autouse=True)
def credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QS_USERNAME", "test.admin")
    monkeypatch.setenv("QS_PASSWORD", "pw")


def table(report: str) -> list[list[str]]:
    rows = [line for line in report.splitlines() if line.startswith("| ") and "---" not in line]
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[1:]]


def run_study(tmp_path: Path, dev: FakeDev, *extra: str) -> str:
    def no_sleep(_: float) -> None:
        return None

    assert main(argv(tmp_path, *extra), transport=httpx.MockTransport(dev), sleep=no_sleep) == 0
    return (tmp_path / "performance.md").read_text(encoding="utf-8")


def test_the_study_measures_every_claim_and_writes_the_table(tmp_path: Path) -> None:
    dev = FakeDev()
    report = run_study(tmp_path, dev)

    rows = table(report)
    assert [r[0] for r in rows] == [c.claim for c in CLAIMS]
    n = {r[0]: int(r[2]) for r in rows}
    for claim in CLAIMS:
        if claim.key == "tda_run":
            assert n[claim.claim] == 2
        elif claim.key == "trading_submit":
            assert n[claim.claim] == 3  # the 409 is left out
        else:
            assert n[claim.claim] == 4, claim.key
    for row in rows:
        assert re.fullmatch(r"[\d.]+ (ms|s)", row[3]) and re.fullmatch(r"[\d.]+ (ms|s)", row[4])
        assert " to " in row[5]
        assert row[6] in {"pass", "fail", "measured", "reference"}
    assert "Test CPU 9000, 8 (16 threads) cores, 32 GB RAM, Ubuntu 24.04" in report
    assert "Jenkins build #160" in report
    assert "risk `risk-hash`" in report and "simulation `simulation-hash`" in report
    assert "1 submit refused with 409" in report
    assert "storage mode quantiles" in report
    assert "30 windows per analysis; 2 repetitions" in report
    assert "dev.test" not in report and "pw" not in report.split()
    assert "Every claim in the table was measured, with no failed call or run." in report
    assert "stored as quantiles" in report and "the p95 is" in report

    # the engine ran each repetition on a new portfolio; Monte Carlo made AAPL's missing fit
    benchmark = [p for p in dev.portfolios if " benchmark " in p["name"]]
    assert len(benchmark) == 4 and len({p["id"] for p in benchmark}) == 4
    assert dev.calibrations_made == 1 and dev.mc_runs == 4
    assert dev.analyses == 2 + 4  # the timed runs, then the timed submits
    assert dev.sign_ins == 2  # once, and again after the token expired


def test_a_resumed_study_keeps_what_was_measured(tmp_path: Path) -> None:
    first = run_study(tmp_path, FakeDev())
    again = FakeDev()
    second = run_study(tmp_path, again, "--resume")
    assert table(second) == table(first)
    assert not [c for c in again.calls if "POST /api/" in c and "login" not in c]


def test_a_claim_that_cannot_be_measured_says_why(tmp_path: Path) -> None:
    report = run_study(tmp_path, FakeDev(simulation_down=True))
    row = next(r for r in table(report) if r[0].startswith("Monte Carlo"))
    assert row[2:] == ["0", "-", "-", "-", "not measured"]
    assert "not measured: GET /api/simulation/calibrations answered 503" in report
    assert next(r for r in table(report) if r[0].startswith("TDA 40"))[2] == "2"
    missing = report.split("## Not measured")[1].split("## Reproduce")[0]
    assert "Monte Carlo" in missing and "503" in missing and "Engine" not in missing


def test_the_percentiles_are_nearest_rank() -> None:
    values = [float(v) for v in range(1, 101)]
    assert (percentile(values, 0.5), percentile(values, 0.95)) == (50.0, 95.0)
    assert percentile([float(v) for v in range(1, 11)], 0.95) == 10.0  # n = 10: the largest
    with pytest.raises(ValueError):
        percentile([], 0.95)


def test_the_bootstrap_interval_is_seeded_and_holds_the_p95() -> None:
    values = list(np.random.default_rng(1).lognormal(0.0, 0.3, 30))
    first = bootstrap_interval(values, 0.95, 2000, np.random.default_rng(performance.SEED))
    again = bootstrap_interval(values, 0.95, 2000, np.random.default_rng(performance.SEED))
    assert first == again
    low, high = first
    assert min(values) <= low <= percentile(values, 0.95) <= high <= max(values)


def test_the_study_needs_the_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QS_PASSWORD")
    with pytest.raises(SystemExit, match="set QS_USERNAME and QS_PASSWORD"):
        main(argv(tmp_path))


def test_the_report_is_written_again_without_calling_dev(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = run_study(tmp_path, FakeDev())
    monkeypatch.delenv("QS_PASSWORD")

    def refuse(request: httpx.Request) -> httpx.Response:
        raise AssertionError(f"called {request.url.path}")

    rendered = [
        a for a in argv(tmp_path, "--render-only") if a not in ("--base-url", "http://dev.test/")
    ]
    rendered[rendered.index("Test CPU 9000")] = "Other CPU"
    assert main(rendered, transport=httpx.MockTransport(refuse)) == 0
    second = (tmp_path / "performance.md").read_text(encoding="utf-8")
    assert table(second) == table(first)
    assert "Other CPU, 8 (16 threads) cores" in second
