"""The validation study's fetch (C16) against a stand-in DEV: it signs in, asks C4 in chunks
through the service's own adapter, signs in again when the token expires, retries a 5xx, pages
through the returns and writes the files the study reads."""

import json
from datetime import date
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from studies import fetch_validation_inputs as fetch
from studies.tda_validation import LENGTHS, STEPS, load_inputs, windows_file

from qs_market.calendars import sessions
from tests.support.fake_c4 import FakeC4

SYMBOLS = ["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH"]
DAYS = sessions("XNYS", date(2024, 1, 2), date(2024, 12, 31))


class FakeDev:
    """Sign-in, the instrument list, paged returns and C4. The first token expires after a few
    correlation calls, and the first instrument list answers 503."""

    def __init__(self) -> None:
        self.ids = {s: uuid4() for s in SYMBOLS}
        self.c4 = FakeC4({i: s for s, i in self.ids.items()}, DAYS, max_work=400_000)
        self.sign_ins = 0
        self.expired: set[str] = set()
        self.listed = 0
        self.return_pages = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/platform/auth/login":
            assert json.loads(request.content) == {"username": "test.analyst", "password": "pw"}
            self.sign_ins += 1
            return httpx.Response(200, json={"access_token": f"token-{self.sign_ins}"})
        token = request.headers.get("Authorization", "").removeprefix("Bearer ")
        if not token or token in self.expired:
            return httpx.Response(401, json={"title": "Unauthorized"})
        if path == "/api/market/instruments":
            self.listed += 1
            if self.listed == 1:
                return httpx.Response(503, text="tunnel hiccup")
            return httpx.Response(
                200, json=[{"symbol": s, "id": str(i)} for s, i in self.ids.items()]
            )
        if path.endswith("/returns"):
            return self._returns(request)
        if len(self.c4.requests) == 3 and not self.expired:
            self.expired.add(token)
            return httpx.Response(401, json={"title": "Unauthorized"})
        return self.c4(request)

    def _returns(self, request: httpx.Request) -> httpx.Response:
        """Two pages per name: the first half of the sessions, then the rest after the cursor."""
        self.return_pages += 1
        UUID(request.url.path.split("/")[-2])
        cursor = request.url.params.get("cursor")
        half = len(DAYS) // 2
        days = DAYS[:half] if cursor is None else [d for d in DAYS if d.isoformat() > cursor]
        items: list[dict[str, Any]] = [
            {"session_date": d.isoformat(), "adj_log_return": None if k == 0 else "0.00100000"}
            for k, d in enumerate(days)
        ]
        following = days[-1].isoformat() if cursor is None else None
        return httpx.Response(200, json={"items": items, "next_cursor": following})


def test_the_fetch_saves_every_setting_and_the_returns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(fetch, "BACKOFF", (0.0, 0.0))
    monkeypatch.setenv("QS_USERNAME", "test.analyst")
    monkeypatch.setenv("QS_PASSWORD", "pw")
    universe = tmp_path / "universe.json"
    universe.write_text(
        json.dumps({"name": "t", "start": "2024-01-02", "end": "2024-12-31", "symbols": SYMBOLS}),
        encoding="utf-8",
    )
    data = tmp_path / "data"
    dev = FakeDev()
    argv = ["--base-url", "http://dev.test/", "--data", str(data), "--universe", str(universe)]

    assert fetch.main(argv, transport=httpx.MockTransport(dev)) == 0

    inputs = load_inputs(data)
    for length in LENGTHS:
        for step in STEPS:
            expected = (len(DAYS) - length) // step + 1
            assert len(inputs.windows[(length, step)]) == expected
            assert inputs.windows[(length, step)][0].symbols == tuple(SYMBOLS)
    # chunked through the adapter: C4 refused a chunk as too large and the adapter shrank it
    assert "Request too large" in dev.c4.refusals
    assert dev.sign_ins == 2  # once, and again when the token expired
    assert dev.listed == 2  # the 503 was retried
    assert dev.return_pages == 2 * len(SYMBOLS)
    assert inputs.returns.symbols == tuple(SYMBOLS)
    assert inputs.returns.values.shape == (len(DAYS), len(SYMBOLS))

    # A second run keeps the files: no correlation request is sent again
    asked = len(dev.c4.requests)
    before = windows_file(data, 60, 5).read_bytes()
    assert fetch.main(argv, transport=httpx.MockTransport(dev)) == 0
    assert len(dev.c4.requests) == asked
    assert windows_file(data, 60, 5).read_bytes() == before


def test_the_fetch_needs_the_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("QS_USERNAME", raising=False)
    monkeypatch.delenv("QS_PASSWORD", raising=False)
    with pytest.raises(SystemExit, match="set QS_USERNAME and QS_PASSWORD"):
        fetch.main(["--base-url", "http://dev.test"])
