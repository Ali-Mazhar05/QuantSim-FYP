"""C-FR-18: the universe files of D1 (Lane C guide §5 code layout, contracts/universes/).

demo-5 holds the guide's 5 demo names over 2019-2024. It must be a subset of tda-40 and
inside its date range, so that the tda-40 data coverage report also proves the demo data.
"""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from qs_market.calendars import sessions

UNIVERSES = Path(__file__).resolve().parents[3] / "contracts" / "universes"


def _load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((UNIVERSES / f"{name}.json").read_text(encoding="utf-8"))
    return data


@pytest.mark.parametrize("name", ["tda-40", "demo-5"])
def test_universe_file_is_well_formed(name: str) -> None:
    universe = _load(name)
    assert set(universe) == set(_load("tda-40")), "same JSON shape as tda-40"
    assert universe["name"] == name
    assert len(universe["symbols"]) == len(set(universe["symbols"])), "no duplicate symbol"
    start, end = date.fromisoformat(universe["start"]), date.fromisoformat(universe["end"])
    assert start < end


def test_demo_5_holds_the_guide_names_and_years() -> None:
    demo = _load("demo-5")
    assert demo["symbols"] == ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL"]
    # 2019-2024 inclusive: the first and last XNYS sessions of those years
    days = sessions("XNYS", date(2019, 1, 1), date(2024, 12, 31))
    assert (demo["start"], demo["end"]) == (days[0].isoformat(), days[-1].isoformat())


def test_demo_5_is_a_subset_of_tda_40_inside_its_date_range() -> None:
    demo, tda = _load("demo-5"), _load("tda-40")
    assert set(demo["symbols"]) <= set(tda["symbols"])
    assert date.fromisoformat(tda["start"]) <= date.fromisoformat(demo["start"])
    assert date.fromisoformat(demo["end"]) <= date.fromisoformat(tda["end"])
