"""Write the C22 planted-fault dataset (C-FR-20) and print its last session date.

    cd services/risk
    uv run --frozen python -m studies.c22.make_dataset

It writes ``contracts/fixtures/c22/QSFLT.json``, a body in the format of Tiingo's daily-price
response (what ``qs_market.vendor.tiingo.parse_prices`` reads), for the test symbol ``QSFLT``.
The bars are generated, never vendor data (handoff file 01, trap 5.8): 600 XNYS sessions from
2022-01-03 of a seeded geometric Brownian motion, with open, high, low, close, volume and the
adjusted fields (no dividend or split, so the adjusted values equal the raw ones).

It then plants the eight faults of ``services/market/tests/realdata/test_faults_in_real_data.py``
with that test's own ``apply_fault`` (copied below; a test checks the copy is identical) at
sessions 50, 110, 170, 230, 290, 350, 410 and 470. The rows are written in date order, as the
vendor sends them, so a planted twin sits next to the bar it copies.

The same seed always writes the same bytes, so the committed file can be checked by writing it
again.
"""

import argparse
import copy
import sys
from collections.abc import Sequence
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np

from qs_market.calendars import sessions

REPO = Path(__file__).resolve().parents[4]
OUT = REPO / "contracts" / "fixtures" / "c22" / "QSFLT.json"

SYMBOL = "QSFLT"
CALENDAR = "XNYS"
FIRST = date(2022, 1, 3)
SESSIONS = 600
SEED = 20220103

START_PRICE = 50.0
DRIFT = 0.0003  # daily log drift
VOLATILITY = 0.015  # daily; the largest move over 600 sessions stays far below the 0.405 outlier
OVERNIGHT = 0.003  # the open's log distance from the previous close
RANGE = 0.006  # how far the high and low reach beyond the open and close
VOLUME = 2_000_000
VOLUME_SPREAD = 0.3
CENT = Decimal("0.01")

# The session index of each fault. The row removed by "missing_session" has the highest index,
# so the others keep their positions (as in the market service's test).
AT = {
    "negative_price": 50,
    "low_above_high": 110,
    "weekend_date": 170,
    "identical_duplicate": 230,
    "conflicting_duplicate": 290,
    "price_jump": 350,
    "zero_volume": 410,
    "missing_session": 470,
}

# The gate's key -> Tiingo's, in the order Tiingo writes them
TIINGO = {
    "date": "date",
    "close": "close",
    "high": "high",
    "low": "low",
    "open": "open",
    "volume": "volume",
    "adj_close": "adjClose",
    "adj_high": "adjHigh",
    "adj_low": "adjLow",
    "adj_open": "adjOpen",
    "adj_volume": "adjVolume",
    "dividend": "divCash",
    "split_factor": "splitFactor",
}

Records = list[dict[str, Any]]


def session_days() -> list[date]:
    """The 600 XNYS sessions from 2022-01-03, by the market service's own calendar."""
    days = sessions(CALENDAR, FIRST, FIRST + timedelta(days=SESSIONS * 2))[:SESSIONS]
    if len(days) != SESSIONS:
        raise AssertionError(f"the calendar gave {len(days)} sessions, not {SESSIONS}")
    return days


def _cents(value: float) -> Decimal:
    return Decimal(f"{value:.2f}")


def clean_records(days: Sequence[date]) -> Records:
    """The generated bars before any fault, in the shape of the cleaning gate's records
    (``parse_prices`` output): Decimal values and ISO dates.

    The close follows a geometric Brownian motion,
    ``C_t = C_{t-1} exp(mu - sigma^2 / 2 + sigma Z_t)`` with ``Z_t ~ N(0, 1)`` (Hull, *Options,
    Futures and Other Derivatives*, ch. 15). The open is the previous close moved by a small
    overnight noise, and the high and low reach a little beyond both."""
    rng = np.random.default_rng(SEED)
    n = len(days)
    steps = DRIFT - VOLATILITY**2 / 2 + VOLATILITY * rng.standard_normal(n)
    close = START_PRICE * np.exp(np.cumsum(steps))
    previous = np.concatenate(([START_PRICE], close[:-1]))
    open_ = previous * np.exp(OVERNIGHT * rng.standard_normal(n))
    high = np.maximum(open_, close) * np.exp(np.abs(RANGE * rng.standard_normal(n)))
    low = np.minimum(open_, close) * np.exp(-np.abs(RANGE * rng.standard_normal(n)))
    volume = np.rint(VOLUME * np.exp(VOLUME_SPREAD * rng.standard_normal(n)))

    records: Records = []
    for i, day in enumerate(days):
        o, c = _cents(open_[i]), _cents(close[i])
        h = max(_cents(high[i]), o, c)
        lo = min(_cents(low[i]), o, c)
        v = Decimal(int(volume[i]))
        records.append(
            {
                "date": day.isoformat(),
                "open": o,
                "high": h,
                "low": lo,
                "close": c,
                "volume": v,
                "adj_open": o,
                "adj_high": h,
                "adj_low": lo,
                "adj_close": c,
                "adj_volume": v,
                "split_factor": Decimal("1.0"),
                "dividend": Decimal("0.0"),
            }
        )
    return records


def apply_fault(work: Records, fault: str, original: Records) -> str:
    """Plant one fault in ``work`` (in place) and return the session it affects."""
    row = work[AT[fault]] if fault != "missing_session" else None
    day: str = original[AT[fault]]["date"]
    if fault == "negative_price" and row:
        row["open"] = Decimal("-5")
    elif fault == "low_above_high" and row:
        row["low"] = row["high"] + Decimal("1")
    elif fault == "weekend_date" and row:
        saturday = date.fromisoformat(day)
        while saturday.weekday() != 5:
            saturday += timedelta(days=1)
        row["date"] = saturday.isoformat()
    elif fault == "identical_duplicate" and row:
        work.append(copy.deepcopy(row))
    elif fault == "conflicting_duplicate" and row:
        twin = copy.deepcopy(row)
        twin["close"] += Decimal("0.5")
        twin["high"] += Decimal("1")
        work.append(twin)
    elif fault == "price_jump" and row:
        row["close"] = row["close"] * Decimal("1.6")
        row["high"] = row["close"]
    elif fault == "zero_volume" and row:
        row["volume"] = Decimal("0")
    elif fault == "missing_session":
        work.pop(AT[fault])
    return day


def planted(clean: Records) -> Records:
    """The eight faults planted in a copy of ``clean``, in the market test's order, then the
    rows sorted by date (stable, so a twin follows the bar it copies)."""
    work = copy.deepcopy(clean)
    for fault in AT:
        apply_fault(work, fault, clean)
    return sorted(work, key=lambda row: str(row["date"]))


def _number(value: Decimal) -> str:
    """A JSON number with exactly the Decimal's digits (``parse_float=Decimal`` reads it back
    unchanged), never in exponent form."""
    return format(value, "f")


def tiingo_body(records: Records) -> str:
    """The records as Tiingo's response body, laid out as the recorded fixtures are."""
    rows = []
    for record in records:
        fields = [f'  "date": "{record["date"]}T00:00:00.000Z"']
        fields += [
            f'  "{name}": {_number(record[key])}' for key, name in TIINGO.items() if key != "date"
        ]
        rows.append(" {\n" + ",\n".join(fields) + "\n }")
    return "[\n" + ",\n".join(rows) + "\n]\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--out", type=Path, default=OUT, help="where to write the file")
    args = parser.parse_args(argv)
    days = session_days()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_bytes(tiingo_body(planted(clean_records(days))).encode("utf-8"))
    print(days[-1].isoformat())
    return 0


if __name__ == "__main__":
    sys.exit(main())
