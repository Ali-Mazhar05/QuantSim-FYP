"""Fetch the inputs of the TDA validation study (C16) from DEV, once.

    QS_USERNAME=test.analyst QS_PASSWORD=... uv run --frozen python -m \\
        studies.fetch_validation_inputs --base-url <apiBaseUrl>

For the 40 names of ``contracts/universes/tda-40.json`` over the universe's dates it saves, under
``studies/data/`` (ignored by git: the data is vendor-derived):

- ``windows-<length>-<step>.json``: the rolling correlation windows of the market service (C4) for
  every length in {40, 60, 90, 120} and step in {1, 5, 10}, fetched by the service's own
  ``MarketCorrelationSource``, which asks in small chunks (ADR 07 D2), one request at a time;
- ``returns.json``: every name's daily adjusted log returns, from
  ``GET /api/market/instruments/{id}/returns``, page by page.

A file already there is kept, so a run that stopped can be started again (``--refresh`` fetches
everything again). The credentials come from QS_USERNAME and QS_PASSWORD and are never printed or
written; neither is the base URL, a temporary tunnel address.
"""

import argparse
import asyncio
import json
import os
import sys
import time
from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx

from qs_risk.adapters.market_correlations import MarketCorrelationSource
from qs_template.errors import ServiceError
from studies.tda_validation import (
    DATA,
    LENGTHS,
    REPO,
    STEPS,
    dump_returns,
    dump_windows,
    returns_file,
    windows_file,
)

UNIVERSE = REPO / "contracts" / "universes" / "tda-40.json"
PAGE_LIMIT = 2000
TIMEOUT = 300.0  # seconds: C4 computes a chunk inside the request
ATTEMPTS = 3
BACKOFF = (5.0, 15.0)  # seconds before the second and third attempt


class SignedInClient:
    """The study's client: signs in, sends the user's token on every call, signs in again when
    the token expires, and retries a dropped connection or a 5xx answer. ``post_json`` is the
    ``Poster`` that ``MarketCorrelationSource`` takes."""

    def __init__(self, client: httpx.AsyncClient, username: str, password: str) -> None:
        self._client = client
        self._username = username
        self._password = password

    async def sign_in(self) -> None:
        response = await self._client.post(
            "/api/platform/auth/login",
            json={"username": self._username, "password": self._password},
        )
        if response.status_code != 200:
            raise SystemExit(f"sign-in failed with HTTP {response.status_code}")
        self._client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"

    async def post_json(self, path: str, *, json: Any) -> Any:
        return await self._send("POST", path, json=json)

    async def get_json(self, path: str, params: dict[str, str | int] | None = None) -> Any:
        return await self._send("GET", path, params=params)

    async def _send(self, method: str, path: str, **kwargs: Any) -> Any:
        signed_in_again = False
        for attempt in range(ATTEMPTS):
            try:
                response = await self._client.request(method, path, **kwargs)
            except httpx.TransportError:
                if attempt + 1 == ATTEMPTS:
                    raise
                await asyncio.sleep(BACKOFF[attempt])
                continue
            if response.status_code == 401 and not signed_in_again:
                signed_in_again = True
                await self.sign_in()
                response = await self._client.request(method, path, **kwargs)
            if response.status_code >= 500 and attempt + 1 < ATTEMPTS:
                await asyncio.sleep(BACKOFF[attempt])
                continue
            if response.status_code >= 400:
                raise _error(response, path)
            return response.json()
        raise AssertionError("unreachable")


def _error(response: httpx.Response, path: str) -> ServiceError:
    """An error answer in the shape the service client gives the adapter."""
    try:
        body: Any = response.json()
    except ValueError:
        body = response.text[:500]
    return ServiceError(
        502,
        "Upstream error",
        f"the API answered {response.status_code} for {path}",
        extra={"upstream_status": response.status_code, "upstream_body": body},
    )


async def instrument_ids(client: SignedInClient, symbols: Sequence[str]) -> dict[str, str]:
    listed = await client.get_json("/api/market/instruments", {"status": "active"})
    ids = {row["symbol"]: row["id"] for row in listed}
    missing = [s for s in symbols if s not in ids]
    if missing:
        raise SystemExit(f"not active in the market service: {', '.join(missing)}")
    return {s: ids[s] for s in symbols}


async def returns_of(
    client: SignedInClient, instrument_id: str, start: date, end: date
) -> list[tuple[date, float | None]]:
    """Every daily adjusted log return in the range, following next_cursor."""
    rows: list[tuple[date, float | None]] = []
    cursor: str | None = None
    while True:
        params: dict[str, str | int] = {
            "from": start.isoformat(),
            "to": end.isoformat(),
            "limit": PAGE_LIMIT,
        }
        if cursor is not None:
            params["cursor"] = cursor
        page = await client.get_json(f"/api/market/instruments/{instrument_id}/returns", params)
        for item in page["items"]:
            value = item["adj_log_return"]
            rows.append(
                (date.fromisoformat(item["session_date"]), None if value is None else float(value))
            )
        cursor = page["next_cursor"]
        if cursor is None:
            return rows


async def fetch(
    client: SignedInClient, universe: dict[str, Any], data: Path, refresh: bool
) -> None:
    symbols: list[str] = universe["symbols"]
    start = date.fromisoformat(universe["start"])
    end = date.fromisoformat(universe["end"])
    ids = await instrument_ids(client, symbols)
    basket = [UUID(ids[s]) for s in symbols]
    source = MarketCorrelationSource(client)
    today = datetime.now(UTC).date()

    for length in LENGTHS:
        for step in STEPS:
            path = windows_file(data, length, step)
            if path.exists() and not refresh:
                print(f"{path.name}: already there, kept")
                continue
            began = time.perf_counter()
            windows = await source.windows(basket, start, end, length, step)
            dump_windows(
                path,
                windows,
                instrument_ids=[str(i) for i in basket],
                start=start,
                end=end,
                length=length,
                step=step,
                fetched=today,
            )
            print(f"{path.name}: {len(windows)} windows in {time.perf_counter() - began:.0f} s")

    path = returns_file(data)
    if path.exists() and not refresh:
        print(f"{path.name}: already there, kept")
        return
    returns = {s: await returns_of(client, ids[s], start, end) for s in symbols}
    dump_returns(path, returns, fetched=today)
    print(f"{path.name}: {sum(len(r) for r in returns.values())} returns of {len(returns)} names")


async def run(
    base_url: str,
    username: str,
    password: str,
    data: Path,
    refresh: bool,
    universe: dict[str, Any],
    transport: httpx.AsyncBaseTransport | None = None,
) -> None:
    async with httpx.AsyncClient(
        base_url=base_url.rstrip("/"), timeout=TIMEOUT, transport=transport
    ) as http:
        client = SignedInClient(http, username, password)
        await client.sign_in()
        await fetch(client, universe, data, refresh)


def main(
    argv: Sequence[str] | None = None, *, transport: httpx.AsyncBaseTransport | None = None
) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base-url", required=True, help="DEV's apiBaseUrl")
    parser.add_argument("--data", type=Path, default=DATA, help="the folder for the files")
    parser.add_argument("--refresh", action="store_true", help="fetch files already there again")
    parser.add_argument(
        "--universe", type=Path, default=UNIVERSE, help="a contracts/universes file"
    )
    args = parser.parse_args(argv)
    username = os.environ.get("QS_USERNAME")
    password = os.environ.get("QS_PASSWORD")
    if not username or not password:
        raise SystemExit("set QS_USERNAME and QS_PASSWORD")
    asyncio.run(
        run(
            args.base_url,
            username,
            password,
            args.data,
            args.refresh,
            json.loads(args.universe.read_text(encoding="utf-8")),
            transport,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
