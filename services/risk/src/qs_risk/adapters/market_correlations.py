"""Rolling correlation windows from the market service (C4), fetched in small chunks
(ADR 07 D2).

C4 allows at most 250 windows and 20,000,000 units of work per call, and computes in plain
Python inside the request, so one large call would hold up the market service for every lane.
This adapter asks for about 4,000,000 units of work at a time instead. Each chunk starts at the
start date of the last window already received: that date is a shared session, and C4 builds its
grid from the shared sessions in the range, so every chunk lands on the grid one unlimited call
would use. The repeated first window is dropped after checking its fingerprint.
"""

import math
from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any, Protocol
from uuid import UUID

from qs_risk.ports import (
    CorrelationChanged,
    CorrelationWindow,
    PermanentCorrelationError,
    parse_window,
)
from qs_template.errors import ServiceError
from qs_template.logging import get_logger

log = get_logger(__name__)

PATH = "/api/market/correlations"
MIN_OBSERVATIONS = 20  # C4's default
WORK_PER_CHUNK = 4_000_000
MAX_WINDOWS_PER_CHUNK = 200
SPAN_MARGIN = 1.5  # calendar days per session, with room for weekends and holidays
MAX_SHRINKS = 5
MAX_DOUBLINGS = 6
TOO_LARGE = "Request too large"


class Poster(Protocol):
    """A POST that returns the JSON body and raises a ServiceError for an error answer:
    ``JsonPoster`` on the service client in the service, a signed-in client in the studies."""

    async def post_json(self, path: str, *, json: Any) -> Any: ...


def windows_per_chunk(n: int, length: int) -> int:
    """``max(1, min(200, 4,000,000 // (length * n(n+1)/2)))``: 81 at 40 names and length 60."""
    pairs = n * (n + 1) // 2
    return max(1, min(MAX_WINDOWS_PER_CHUNK, WORK_PER_CHUNK // (length * pairs)))


def chunk_span(n: int, length: int, step: int) -> int:
    """Calendar days per chunk: ``ceil(((target - 1) * step + length) * 1.5)``."""
    target = windows_per_chunk(n, length)
    return math.ceil(((target - 1) * step + length) * SPAN_MARGIN)


class MarketCorrelationSource:
    def __init__(self, poster: Poster) -> None:
        self._poster = poster

    async def windows(
        self, instrument_ids: Sequence[UUID], start: date, end: date, length: int, step: int
    ) -> list[CorrelationWindow]:
        span = chunk_span(len(instrument_ids), length, step)
        cursor = start
        received: list[CorrelationWindow] = []
        doublings = 0
        while True:
            span, chunk_end, answer = await self._chunk(
                instrument_ids, cursor, end, span, length, step
            )
            new = [parse_window(w) for w in answer["windows"]]
            if received and new and new[0].start == received[-1].start:
                if new[0].fingerprint != received[-1].fingerprint:
                    raise CorrelationChanged(
                        f"the window starting {new[0].start} changed while it was fetched"
                    )
                new = new[1:]
            received += new
            if chunk_end == end:
                return received
            if not new:
                doublings += 1
                if doublings > MAX_DOUBLINGS:
                    raise PermanentCorrelationError(
                        "no windows: a long gap in the sessions the instruments share"
                    )
                span *= 2
                continue
            doublings = 0
            cursor = received[-1].start

    async def _chunk(
        self,
        instrument_ids: Sequence[UUID],
        cursor: date,
        end: date,
        span: int,
        length: int,
        step: int,
    ) -> tuple[int, date, Any]:
        """One chunk from ``cursor``: shrinks the span and asks again while C4 says it is too large.
        Returns the span that worked, the chunk's end and C4's answer."""
        for _ in range(MAX_SHRINKS + 1):
            chunk_end = min(end, cursor + timedelta(days=span))
            body = {
                "instrument_ids": [str(i) for i in instrument_ids],
                "rolling": {
                    "length": length,
                    "step": step,
                    "start": cursor.isoformat(),
                    "end": chunk_end.isoformat(),
                },
                "min_observations": MIN_OBSERVATIONS,
            }
            try:
                return span, chunk_end, await self._poster.post_json(PATH, json=body)
            except ServiceError as error:
                upstream = error.extra.get("upstream_status", error.status)
                problem = error.extra.get("upstream_body")
                title = problem.get("title") if isinstance(problem, dict) else None
                detail = problem.get("detail") if isinstance(problem, dict) else None
                if upstream == 422 and title == TOO_LARGE:
                    log.info("correlation chunk too large; shrinking", span=span)
                    span = max(1, math.floor(span * 0.75))
                    continue
                if upstream in (404, 422):
                    raise PermanentCorrelationError(detail or str(error)) from error
                raise
        raise PermanentCorrelationError("C4 refused every chunk size")
