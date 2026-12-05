"""The risk service's contract with the market's correlation API (C4), as its consumer.

(a) Every field the adapter reads is in the market's published OpenAPI document, with the type
the adapter expects. A market change that renames or retypes one fails this test in the market's
own pull request, because Jenkins checks every project on every pull request.
(b) The recorded fixture (C3) parses through the file adapter: 6 names, fewer than an analysis
needs, but the adapter itself has no minimum.
"""

import json
import math
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from qs_risk.adapters.file_correlations import FileCorrelationSource

REPO = Path(__file__).resolve().parents[4]
MARKET_OPENAPI = REPO / "frontend" / "src" / "services" / "generated" / "market" / "openapi.json"
C3 = REPO / "contracts" / "fixtures" / "correlation_rolling_60_5.json"


def schemas() -> dict[str, Any]:
    document = json.loads(MARKET_OPENAPI.read_text(encoding="utf-8"))
    found: dict[str, Any] = document["components"]["schemas"]
    return found


def test_the_fields_the_adapter_reads_are_in_the_market_contract() -> None:
    every = schemas()
    response = every["CorrelationResponse"]
    assert "windows" in response["required"]
    assert response["properties"]["windows"]["items"]["$ref"].endswith("/MatrixOut")

    window = every["MatrixOut"]
    fields = window["properties"]
    assert {"start", "end", "n_obs", "fingerprint", "symbols", "matrix", "unavailable"} <= set(
        window["required"]
    )
    assert (fields["start"]["type"], fields["start"]["format"]) == ("string", "date")
    assert (fields["end"]["type"], fields["end"]["format"]) == ("string", "date")
    assert fields["n_obs"]["type"] == "integer"
    assert fields["fingerprint"]["type"] == "string"
    assert fields["symbols"]["items"]["type"] == "string"
    # cells are decimal strings or null, never JSON numbers
    cell = fields["matrix"]["items"]["items"]
    assert sorted(option["type"] for option in cell["anyOf"]) == ["null", "string"]
    assert fields["unavailable"]["items"]["$ref"].endswith("/Unavailable")

    unavailable = every["Unavailable"]
    assert set(unavailable["required"]) == {"row", "column", "reason"}
    assert set(unavailable["properties"]["reason"]["enum"]) == {
        "insufficient_observations",
        "constant_series",
    }


async def test_the_recorded_fixture_parses_through_the_file_adapter() -> None:
    source = FileCorrelationSource(C3)
    windows = await source.windows(
        [uuid.uuid4() for _ in range(6)], date(2019, 1, 2), date(2021, 12, 31), 60, 5
    )

    assert len(windows) == 140
    for window in windows:
        assert window.symbols == ("AAPL", "KO", "MSFT", "NVDA", "SPY", "TSLA")
        assert window.matrix.shape == (6, 6)
        assert all(math.isfinite(v) for v in window.matrix.ravel())
        assert window.n_obs == 60 and len(window.fingerprint) == 64
        assert window.start < window.end
    assert [w.start for w in windows] == sorted(w.start for w in windows)
