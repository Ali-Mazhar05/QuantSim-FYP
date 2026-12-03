"""A stand-in for the market service's correlation API (C4), as an httpx transport.

The limits, the window grid and the work count are copied from
``services/market/src/qs_market/correlation.py`` and ``api_correlation.py`` (``MAX_INSTRUMENTS``,
``MAX_WINDOWS``, ``MAX_WORK``, ``rolling_windows`` and ``correlate``), and the refusals use the
same titles: 404 "Unknown instruments", 422 "Instruments without returns", 422 "Basket too large"
and 422 "Request too large". The market package is not imported: this is the contract as the
risk service relies on it.

The matrices are cheap deterministic numbers, not real correlations: the adapter tests check
which windows come back and in what order, not their values.
"""

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from uuid import UUID

import httpx

MAX_INSTRUMENTS = 40
MAX_WINDOWS = 250
MAX_WORK = 20_000_000  # windows x shared sessions x pairs
NOT_FOUND = "urn:quantsim:problem:not-found"
INVALID = "urn:quantsim:problem:invalid-correlation-request"


def _problem(status: int, type_: str, title: str, detail: str) -> httpx.Response:
    return httpx.Response(
        status,
        json={"type": type_, "title": title, "status": status, "detail": detail},
        headers={"Content-Type": "application/problem+json"},
    )


@dataclass
class FakeC4:
    """``symbols`` maps the known instrument ids to symbols; every instrument has a return on
    every one of ``sessions`` unless ``missing`` says otherwise. ``limited=False`` lifts the
    three limits, to get the answer one unlimited call would give. Bump ``revision`` to change
    every fingerprint, as a vendor correction would."""

    symbols: Mapping[UUID, str]
    sessions: list[date]
    limited: bool = True
    max_work: int = MAX_WORK
    missing: Mapping[UUID, set[date]] = field(default_factory=dict)
    revision: int = 0
    requests: list[dict[str, Any]] = field(default_factory=list)
    refusals: list[str] = field(default_factory=list)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/market/correlations"
        body = json.loads(request.content)
        self.requests.append(body)
        response = self._answer(body)
        if response.status_code != 200:
            self.refusals.append(str(response.json()["title"]))
        return response

    def _answer(self, body: dict[str, Any]) -> httpx.Response:
        ids = [UUID(i) for i in body["instrument_ids"]]
        unknown = [str(i) for i in ids if i not in self.symbols]
        if unknown:
            detail = f"No instrument has the id: {', '.join(unknown)}."
            return _problem(404, NOT_FOUND, "Unknown instruments", detail)
        if len(ids) > MAX_INSTRUMENTS and self.limited:
            return _problem(422, INVALID, "Basket too large", f"{len(ids)} instruments")
        rolling = body["rolling"]
        low, high = date.fromisoformat(rolling["start"]), date.fromisoformat(rolling["end"])
        length, step = int(rolling["length"]), int(rolling["step"])
        days = {
            i: {d for d in self.sessions if low <= d <= high} - self.missing.get(i, set())
            for i in ids
        }
        empty = sorted(self.symbols[i] for i in ids if not days[i])
        if empty:
            detail = f"No returns between {low} and {high} for: {', '.join(empty)}."
            return _problem(422, INVALID, "Instruments without returns", detail)
        # The grid: whole windows over the sessions every instrument has (rolling_windows)
        shared = sorted(set.intersection(*days.values()))
        count = 0 if len(shared) < length else (len(shared) - length) // step + 1
        if self.limited and count > MAX_WINDOWS:
            return _problem(422, INVALID, "Request too large", f"{count} windows, at most 250")
        pairs = len(ids) * (len(ids) + 1) // 2
        if self.limited and count * length * pairs > self.max_work:
            return _problem(
                422, INVALID, "Request too large", "the windows are too long for the basket size"
            )
        names = sorted(self.symbols[i] for i in ids)
        keys = ",".join(sorted(str(i) for i in ids))
        windows = []
        for k in range(count):
            start, end = shared[k * step], shared[k * step + length - 1]
            stamp = f"{keys}|{start}|{end}|{self.revision}"
            windows.append(
                {
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "n_obs": length,
                    "fingerprint": hashlib.sha256(stamp.encode()).hexdigest(),
                    "symbols": names,
                    "matrix": _matrix(len(names), start),
                    "unavailable": [],
                }
            )
        return httpx.Response(
            200,
            json={
                "method": "pearson-adj-log-return",
                "method_version": 1,
                "min_observations": body.get("min_observations", 20),
                "windows": windows,
            },
        )


def _matrix(n: int, start: date) -> list[list[str]]:
    seed = start.toordinal()
    rows = [["1.00000000"] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            value = 0.2 + 0.5 * (((seed * 31 + i * 7 + j * 13) % 97) / 97)
            rows[i][j] = rows[j][i] = f"{value:.8f}"
    return rows
