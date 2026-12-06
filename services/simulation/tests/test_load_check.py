"""The load check (B-NFR-01, B-NFR-02) against a stand-in deployment: it signs in, sends every
kind of request it times, reports p50 and p95 per endpoint against its target, fails on a wrong
status or a slow p95, and never prints the credentials or the base URL."""

import io
import json
import uuid
from typing import Any

import httpx
import pytest
from studies import load_check
from studies.load_check import Endpoint, main, percentile

BASE = "https://secret-tunnel.example"
PASSWORD = "pa55-w0rd-never-shown"
CALIBRATION = str(uuid.uuid4())
INSTRUMENT = str(uuid.uuid4())
RUN = str(uuid.uuid4())


class FakeDeployment:
    """The routes the check calls; ``broken`` answers 500 on one of them."""

    def __init__(self, *, broken: str | None = None, empty: bool = False) -> None:
        self.broken = broken
        self.empty = empty
        self.calls: list[tuple[str, str]] = []
        self.unauthorised = 0
        self.keys: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        method, path = request.method, request.url.path
        self.calls.append((method, path))
        if path == load_check.LOGIN:
            body = json.loads(request.content)
            assert body == {"username": "test.quant", "password": PASSWORD}
            return httpx.Response(200, json={"access_token": "tok", "refresh_token": "r"})
        if request.headers.get("Authorization") != "Bearer tok":
            self.unauthorised += 1
            return httpx.Response(401)
        if self.broken and path.endswith(self.broken):
            return httpx.Response(500, json={"title": "boom"})
        sim = load_check.SIMULATION
        if method == "GET" and path == f"{sim}/calibrations":
            assert request.url.params["converged"] == "true"
            items = (
                []
                if self.empty
                else [
                    {
                        "id": CALIBRATION,
                        "calibration": {"instrument_id": INSTRUMENT, "model": "gbm"},
                    }
                ]
            )
            return httpx.Response(200, json={"items": items, "next_cursor": None})
        if method == "GET" and path == f"{sim}/runs":
            runs = [{"id": RUN, "median_path_index": 7}]
            return httpx.Response(200, json={"items": runs, "next_cursor": None})
        if method == "POST" and path == f"{sim}/runs":
            body = json.loads(request.content)
            assert body["instruments"] == [
                {"instrument_id": INSTRUMENT, "calibration_id": CALIBRATION}
            ]
            self.keys.append(request.headers["Idempotency-Key"])
            return httpx.Response(202, json={"id": str(uuid.uuid4())})
        if method == "POST" and path == f"{sim}/calibrations":
            body = json.loads(request.content)
            assert body["instrument_id"] == INSTRUMENT and body["model"] == "gbm"
            return httpx.Response(202, json={"id": str(uuid.uuid4())})
        if method == "GET" and path in (f"{sim}/runs/{RUN}", f"{sim}/runs/{RUN}/quantiles"):
            return httpx.Response(200, json={})
        if method == "GET" and path == f"{sim}/runs/{RUN}/ticks":
            assert request.url.params["path"] == "7"
            return httpx.Response(200, json={"items": []})
        return httpx.Response(404)


def run_check(
    monkeypatch: pytest.MonkeyPatch, fake: FakeDeployment, *extra: str
) -> tuple[int, str]:
    monkeypatch.setenv("QS_USERNAME", "test.quant")
    monkeypatch.setenv("QS_PASSWORD", PASSWORD)
    out = io.StringIO()
    argv = ["--base-url", BASE, "--submits", "50", "--reads", "50", "--concurrency", "8", *extra]
    code = main(argv, out=out, transport=httpx.MockTransport(fake))
    return code, out.getvalue()


def test_a_healthy_deployment_passes_every_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeDeployment()
    code, output = run_check(monkeypatch, fake)
    assert code == 0, output
    lines = output.splitlines()
    assert lines[-1] == "PASS"
    for name in (
        "POST /runs",
        "POST /calibrations",
        "GET /runs/{id}",
        "GET /runs/{id}/quantiles",
        "GET /runs",
        "GET /runs/{id}/ticks",
    ):
        [row] = [line for line in lines if line.split("  ")[0].strip() == name]
        assert row.split()[-1] == "PASS" and " 50 " in row, row
    sim = load_check.SIMULATION
    assert fake.calls.count(("POST", f"{sim}/runs")) == 50
    assert fake.calls.count(("POST", f"{sim}/calibrations")) == 50
    assert fake.calls.count(("GET", f"{sim}/runs/{RUN}/ticks")) == 50
    assert fake.unauthorised == 0 and len(set(fake.keys)) == 50  # a fresh key per submit
    assert PASSWORD not in output and "test.quant" not in output and BASE not in output


def test_a_wrong_status_fails_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    code, output = run_check(monkeypatch, FakeDeployment(broken="/quantiles"))
    assert code == 1
    [row] = [line for line in output.splitlines() if line.startswith("GET /runs/{id}/quantiles")]
    assert "FAIL" in row and "50 x HTTP 500" in row
    assert output.splitlines()[-1] == "FAIL"


def test_nothing_to_read_stops_the_check_with_a_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    code, output = run_check(monkeypatch, FakeDeployment(empty=True))
    assert code == 2 and "no converged calibration" in output


def test_missing_credentials_are_refused_before_any_call(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QS_USERNAME", raising=False)
    monkeypatch.delenv("QS_PASSWORD", raising=False)
    fake = FakeDeployment()
    out = io.StringIO()
    assert main(["--base-url", BASE], out=out, transport=httpx.MockTransport(fake)) == 2
    assert fake.calls == [] and "QS_USERNAME" in out.getvalue()


def test_a_slow_p95_fails_and_a_fast_one_passes() -> None:
    slow = Endpoint("POST /runs", load_check.SUBMIT_TARGET, 202)
    for i in range(100):  # 6 of 100 over the target: the nearest-rank p95 is over it
        slow.record(0.9 if i >= 94 else 0.1, 202)
    assert not slow.passed and slow.line().split()[-1] == "FAIL"
    fast = Endpoint("POST /runs", load_check.SUBMIT_TARGET, 202)
    for i in range(100):  # 5 of 100 over: the p95 is the 95th value, under the target
        fast.record(0.9 if i >= 95 else 0.1, 202)
    assert fast.passed
    assert not Endpoint("GET /runs", 2.0, 200).passed  # nothing measured is not a pass


def test_percentile_is_nearest_rank() -> None:
    values: list[Any] = [5, 1, 4, 2, 3]
    assert percentile(values, 0.5) == 3 and percentile(values, 0.95) == 5
    assert percentile([0.2], 0.95) == 0.2
    with pytest.raises(ValueError, match="no values"):
        percentile([], 0.5)
