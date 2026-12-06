"""The market adapter fetches rolling windows in chunks that C4 accepts, and the chunks add up to
exactly the windows of one unlimited call (ADR 07 D2, C-FR-12, C-NFR-11). It runs through the real
service client (K3) and JsonPoster, against a fake C4 with the real limits."""

import uuid
from datetime import date
from itertools import pairwise
from typing import Any

import exchange_calendars as xcals
import httpx
import numpy as np
import pytest

from qs_risk.adapters.market_client import JsonPoster
from qs_risk.adapters.market_correlations import MarketCorrelationSource, windows_per_chunk
from qs_risk.ports import (
    CorrelationChanged,
    CorrelationWindow,
    PermanentCorrelationError,
    parse_window,
)
from qs_template.service_client import ServiceClient
from tests.support.fake_c4 import FakeC4

START, END = date(2015, 1, 2), date(2026, 6, 30)
SESSIONS = [
    ts.date()
    for ts in xcals.get_calendar("XNYS", start="2015-01-01").sessions_in_range(
        START.isoformat(), END.isoformat()
    )
]
IDS = [uuid.UUID(int=i + 1) for i in range(40)]
SYMBOLS = {i: f"N{n:02d}" for n, i in enumerate(IDS)}


class Token:
    async def token(self) -> str:
        return "service-token"


async def no_sleep(_: float) -> None:
    return None


def source_for(fake: Any) -> MarketCorrelationSource:
    client = ServiceClient(
        "http://market:8000",
        caller="risk",
        tokens=Token(),
        transport=httpx.MockTransport(fake),
        sleep=no_sleep,
    )
    return MarketCorrelationSource(JsonPoster(client))


def one_call(
    fake: FakeC4, ids: list[uuid.UUID], start: date, end: date, length: int = 60, step: int = 5
) -> list[CorrelationWindow]:
    """What one unlimited request for the whole range answers: the reference for the chunks."""
    body = {
        "instrument_ids": [str(i) for i in ids],
        "rolling": {"length": length, "step": step, "start": str(start), "end": str(end)},
        "min_observations": 20,
    }
    request = httpx.Request("POST", "http://market:8000/api/market/correlations", json=body)
    response = fake(request)
    assert response.status_code == 200, response.text
    return [parse_window(w) for w in response.json()["windows"]]


def summary(windows: list[CorrelationWindow]) -> list[tuple[date, date, int, str]]:
    return [(w.start, w.end, w.n_obs, w.fingerprint) for w in windows]


async def test_batches_equal_one_unlimited_call() -> None:
    chunked = FakeC4(SYMBOLS, SESSIONS)
    windows = await source_for(chunked).windows(IDS, START, END, 60, 5)

    reference = one_call(FakeC4(SYMBOLS, SESSIONS, limited=False), IDS, START, END)

    assert len(reference) > 250  # more than one call may hold
    assert summary(windows) == summary(reference)
    assert all(np.array_equal(a.matrix, b.matrix) for a, b in zip(windows, reference, strict=True))
    # several small calls, each inside C4's limits, none refused
    assert len(chunked.requests) > 1 and chunked.refusals == []
    assert windows_per_chunk(40, 60) == 81


async def test_a_request_too_large_shrinks_the_chunk_and_retries() -> None:
    # C4 accepts half the work this adapter asks for at first
    fake = FakeC4(SYMBOLS, SESSIONS, max_work=2_000_000)
    windows = await source_for(fake).windows(IDS, START, END, 60, 5)

    reference = one_call(FakeC4(SYMBOLS, SESSIONS, limited=False), IDS, START, END)
    assert "Request too large" in fake.refusals
    assert summary(windows) == summary(reference)


async def test_a_basket_that_c4_refuses_at_every_size_fails_permanently() -> None:
    fake = FakeC4(SYMBOLS, SESSIONS, max_work=1)
    with pytest.raises(PermanentCorrelationError, match="every chunk size"):
        await source_for(fake).windows(IDS, START, END, 60, 5)
    assert fake.refusals == ["Request too large"] * 6  # the first try and 5 shrinks


async def test_unknown_instruments_fail_permanently() -> None:
    stranger = uuid.uuid4()
    fake = FakeC4(SYMBOLS, SESSIONS)
    with pytest.raises(PermanentCorrelationError, match="No instrument has the id"):
        await source_for(fake).windows([*IDS[:7], stranger], START, END, 60, 5)
    assert fake.refusals == ["Unknown instruments"]


async def test_instruments_without_returns_fail_permanently() -> None:
    gone = {IDS[0]: set(SESSIONS)}
    fake = FakeC4(SYMBOLS, SESSIONS, missing=gone)
    with pytest.raises(PermanentCorrelationError, match="No returns"):
        await source_for(fake).windows(IDS[:8], START, END, 60, 5)


async def test_a_changed_fingerprint_on_the_repeated_window_is_transient() -> None:
    fake = FakeC4(SYMBOLS, SESSIONS)

    def changing(request: httpx.Request) -> httpx.Response:
        response = fake(request)
        fake.revision += 1  # every later chunk sees corrected data
        return response

    with pytest.raises(CorrelationChanged):
        await source_for(changing).windows(IDS, START, END, 60, 5)


async def test_a_market_that_is_down_is_transient() -> None:
    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    with pytest.raises(Exception) as caught:
        await source_for(down).windows(IDS[:8], START, END, 60, 5)
    assert not isinstance(caught.value, PermanentCorrelationError)
    assert "upstream-down" in getattr(caught.value, "type", "")


async def test_a_gap_in_the_shared_sessions_doubles_the_span() -> None:
    # Two years with no shared session, longer than a chunk (about 690 days at 40 names): the
    # chunk from the last window before the gap brings nothing new, so it is asked again from
    # the same start with twice the span
    gap = {d for d in SESSIONS if date(2016, 1, 1) <= d <= date(2017, 12, 31)}
    end = date(2019, 6, 30)
    fake = FakeC4(SYMBOLS, SESSIONS, missing={IDS[0]: gap})
    windows = await source_for(fake).windows(IDS, START, end, 60, 5)
    reference = one_call(
        FakeC4(SYMBOLS, SESSIONS, limited=False, missing={IDS[0]: gap}), IDS, START, end
    )

    assert summary(windows) == summary(reference)
    starts = [r["rolling"]["start"] for r in fake.requests]
    assert any(a == b for a, b in pairwise(starts))


async def test_the_request_is_the_c4_rolling_body_with_a_stable_key() -> None:
    seen: list[httpx.Request] = []
    fake = FakeC4(SYMBOLS, SESSIONS)

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return fake(request)

    await source_for(record).windows(IDS[:8], START, date(2015, 12, 31), 60, 5)
    body = fake.requests[0]
    assert body == {
        "instrument_ids": [str(i) for i in IDS[:8]],
        "rolling": {"length": 60, "step": 5, "start": "2015-01-02", "end": body["rolling"]["end"]},
        "min_observations": 20,
    }
    assert seen[0].headers["Authorization"] == "Bearer service-token"
    assert seen[0].headers["X-Calling-Service"] == "risk"
    assert len(seen[0].headers["Idempotency-Key"]) == 32
