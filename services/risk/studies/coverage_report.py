"""Data readiness (D1, C-FR-18): does every name of a universe have its daily prices?

    QS_USERNAME=test.analyst QS_PASSWORD=... uv run python studies/coverage_report.py \\
        --env dev --base-url <apiBaseUrl> --universe ../../contracts/universes/tda-40.json

For each symbol it reads the clean bars and the open gaps through the market API, compares
the bars with the XNYS sessions between the universe's start and the earlier of its end and
the last completed session, and writes docs/report/data-coverage-<env>.md. A name passes
with at least 98% of the expected sessions, an adjusted close on every bar and no duplicate
session. For the names that fail it prints, and never sends, the backfill requests an admin
can start (at most 3 symbols each).

The credentials come from QS_USERNAME and QS_PASSWORD and are never printed or written. The
base URL is not written to the report either: it is a temporary tunnel address.
"""

import argparse
import json
import os
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx

from qs_market.calendars import session_close, sessions

CALENDAR = "XNYS"
PASS_COVERAGE = 98.0
SYMBOLS_PER_BACKFILL = 3
PAGE_LIMIT = 2000
REPORTS = Path(__file__).resolve().parents[3] / "docs" / "report"


@dataclass(frozen=True)
class Coverage:
    """How completely one symbol's bars cover its expected sessions."""

    symbol: str
    expected: int
    present: int
    missing_adjusted: int
    duplicates: int
    first: date | None
    last: date | None
    open_gaps: int
    missing: tuple[date, ...]  # expected sessions without a bar
    known: bool = True  # False when the market service has no such instrument

    @property
    def percent(self) -> float:
        return 100.0 * self.present / self.expected if self.expected else 0.0

    @property
    def passed(self) -> bool:
        return (
            self.known
            and self.percent >= PASS_COVERAGE
            and self.missing_adjusted == 0
            and self.duplicates == 0
        )


def expected_sessions(start: date, end: date, now: datetime) -> list[date]:
    """XNYS sessions from ``start`` to the earlier of ``end`` and the last completed session."""
    return [s for s in sessions(CALENDAR, start, end) if session_close(CALENDAR, s) <= now]


def summarise(
    symbol: str,
    expected: Sequence[date],
    bars: Sequence[dict[str, Any]],
    gaps: Sequence[dict[str, Any]],
) -> Coverage:
    """The coverage of one symbol from the bars and open gaps the market API returned."""
    window = set(expected)
    days = [date.fromisoformat(str(bar["session_date"])) for bar in bars]
    inside = [d for d in days if d in window]
    counts = Counter(inside)
    present = set(counts)
    gap_days = [date.fromisoformat(str(gap["session_date"])) for gap in gaps]
    return Coverage(
        symbol=symbol,
        expected=len(window),
        present=len(present),
        missing_adjusted=sum(
            1
            for bar, day in zip(bars, days, strict=True)
            if day in window and bar.get("adj_close") is None
        ),
        duplicates=sum(n - 1 for n in counts.values()),
        first=min(inside, default=None),
        last=max(inside, default=None),
        open_gaps=sum(1 for d in gap_days if d in window),
        missing=tuple(sorted(window - present)),
    )


def unknown(symbol: str, expected: Sequence[date]) -> Coverage:
    """A symbol the market service does not list: nothing is present."""
    return Coverage(symbol, len(expected), 0, 0, 0, None, None, 0, tuple(expected), known=False)


def _needs(row: Coverage) -> tuple[date, ...]:
    """The sessions to fetch again for one name: its missing sessions, or its first to last
    bar when none is missing (so bars without an adjusted close are fetched again)."""
    return row.missing or tuple(d for d in (row.first, row.last) if d is not None)


def backfill_requests(rows: Sequence[Coverage]) -> list[dict[str, Any]]:
    """The backfill bodies for the failing names the market service knows, 3 symbols each,
    from the first to the last session any name of the group needs."""
    failing = [r for r in rows if r.known and not r.passed]
    requests = []
    for i in range(0, len(failing), SYMBOLS_PER_BACKFILL):
        group = failing[i : i + SYMBOLS_PER_BACKFILL]
        days = [d for r in group for d in _needs(r)]
        if not days:
            continue
        requests.append(
            {
                "mode": "backfill",
                "symbols": [r.symbol for r in group],
                "start": min(days).isoformat(),
                "end": max(days).isoformat(),
            }
        )
    return requests


def render(env: str, generated: date, universe: dict[str, Any], rows: Sequence[Coverage]) -> str:
    """The Markdown report. It never contains the base URL or any credential."""
    passed = sum(r.passed for r in rows)
    expected = sum(r.expected for r in rows)
    present = sum(r.present for r in rows)
    overall = 100.0 * present / expected if expected else 0.0
    lines = [
        f"# Data coverage: {env.upper()}",
        "",
        f"Generated {generated.isoformat()} by `services/risk/studies/coverage_report.py` "
        f"for the universe `{universe['name']}` ({len(rows)} names), sessions of the "
        f"{CALENDAR} calendar from {universe['start']} to {universe['end']} that had closed "
        "when the report ran.",
        "",
        f"A name passes with at least {PASS_COVERAGE:g}% of the expected sessions, an adjusted "
        "close on every bar and no duplicate session (C-FR-18). Open gaps are the market "
        "service's own record of sessions it has no clean bar for.",
        "",
        "| Symbol | Expected | Present | Coverage | No adjusted close | Duplicates "
        "| First | Last | Open gaps | Result |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        result = (
            "pass" if r.passed else ("fail: not in the market service" if not r.known else "fail")
        )
        lines.append(
            f"| {r.symbol} | {r.expected} | {r.present} | {r.percent:.2f}% "
            f"| {r.missing_adjusted} | {r.duplicates} | {r.first or '-'} | {r.last or '-'} "
            f"| {r.open_gaps} | {result} |"
        )
    lines += [
        "",
        f"**Totals:** {passed} of {len(rows)} names pass. {present} of {expected} expected "
        f"sessions present ({overall:.2f}%).",
        "",
    ]
    return "\n".join(lines)


class MarketApi:
    """The few market and platform calls the report needs, signed in as one user."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def sign_in(self, username: str, password: str) -> None:
        response = self._client.post(
            "/api/platform/auth/login", json={"username": username, "password": password}
        )
        if response.status_code != 200:
            raise SystemExit(f"sign-in failed with HTTP {response.status_code}")
        token = response.json()["access_token"]
        self._client.headers["Authorization"] = f"Bearer {token}"

    def instruments(self) -> dict[str, str]:
        """Symbol to instrument id, for the active instruments."""
        response = self._client.get("/api/market/instruments", params={"status": "active"})
        response.raise_for_status()
        return {row["symbol"]: row["id"] for row in response.json()}

    def bars(self, instrument_id: str, start: date, end: date) -> Iterator[dict[str, Any]]:
        """Every bar in the window, following next_cursor from page to page."""
        cursor: str | None = None
        while True:
            params: dict[str, str | int] = {
                "from": start.isoformat(),
                "to": end.isoformat(),
                "limit": PAGE_LIMIT,
            }
            if cursor is not None:
                params["cursor"] = cursor
            response = self._client.get(
                f"/api/market/instruments/{instrument_id}/bars", params=params
            )
            response.raise_for_status()
            page = response.json()
            yield from page["items"]
            cursor = page["next_cursor"]
            if cursor is None:
                return

    def open_gaps(self, instrument_id: str) -> list[dict[str, Any]]:
        response = self._client.get(
            f"/api/market/instruments/{instrument_id}/gaps", params={"status": "open"}
        )
        response.raise_for_status()
        gaps: list[dict[str, Any]] = response.json()
        return gaps


def measure(api: MarketApi, universe: dict[str, Any], now: datetime) -> list[Coverage]:
    """The coverage of every symbol of the universe, in the universe's order."""
    start = date.fromisoformat(universe["start"])
    end = date.fromisoformat(universe["end"])
    expected = expected_sessions(start, end, now)
    ids = api.instruments()
    rows = []
    for symbol in universe["symbols"]:
        if symbol not in ids:
            rows.append(unknown(symbol, expected))
            continue
        bars = list(api.bars(ids[symbol], start, end))
        rows.append(summarise(symbol, expected, bars, api.open_gaps(ids[symbol])))
    return rows


def main(argv: Sequence[str] | None = None, *, transport: httpx.BaseTransport | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--env", required=True, help="the environment name, for example dev")
    parser.add_argument("--base-url", required=True, help="the environment's apiBaseUrl")
    parser.add_argument("--universe", required=True, type=Path, help="a contracts/universes file")
    parser.add_argument("--out", type=Path, default=REPORTS, help="the folder for the report")
    args = parser.parse_args(argv)

    username = os.environ.get("QS_USERNAME")
    password = os.environ.get("QS_PASSWORD")
    if not username or not password:
        raise SystemExit("set QS_USERNAME and QS_PASSWORD")
    universe = json.loads(args.universe.read_text(encoding="utf-8"))
    now = datetime.now(UTC)

    with httpx.Client(
        base_url=args.base_url.rstrip("/"), timeout=60.0, transport=transport
    ) as client:
        api = MarketApi(client)
        api.sign_in(username, password)
        rows = measure(api, universe, now)

    report = args.out / f"data-coverage-{args.env}.md"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(render(args.env, now.date(), universe, rows), encoding="utf-8", newline="\n")

    passed = sum(r.passed for r in rows)
    print(f"{passed} of {len(rows)} names pass; report written to {report.name}")
    for row in rows:
        if not row.known:
            print(f"{row.symbol}: not listed by the market service; it cannot be backfilled")
    for body in backfill_requests(rows):
        print("backfill (not sent):", json.dumps(body))
    return 0 if passed == len(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
