"""Where analyses read their correlations: a file, the market service, or nothing; and the job is
registered only when there is a source. Also the file adapter's own rules and the reason rule of
ADR 07 D2."""

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from qs_risk.adapters.file_correlations import FileCorrelationSource
from qs_risk.adapters.market_correlations import MarketCorrelationSource
from qs_risk.composition import build_handlers, correlation_source
from qs_risk.ports import PermanentCorrelationError, parse_window, symbol_reasons
from qs_risk.settings import RiskSettings
from qs_risk.tda_job import KIND
from qs_template import Database
from tests.support.correlations import make_correlation_file


def settings(**extra: Any) -> RiskSettings:
    return RiskSettings(
        database_url=SecretStr("postgresql+asyncpg://unused:unused@127.0.0.1:1/unused"),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        auth_jwks_url="http://127.0.0.1:1/jwks.json",
        content_hash="test-hash",
        environment="local",
        **extra,
    )


def test_without_a_file_or_a_market_url_there_is_no_source_and_no_job() -> None:
    plain = settings()
    assert correlation_source(plain) is None
    assert KIND not in build_handlers(plain, Database(plain), None)


def test_a_file_wins_over_the_market(tmp_path: Path) -> None:
    path = make_correlation_file(tmp_path / "w.json", 8, 3, seed=1)
    chosen = settings(risk_correlation_file=str(path), risk_market_url="http://market:8000")
    source = correlation_source(chosen)
    assert isinstance(source, FileCorrelationSource)
    assert KIND in build_handlers(chosen, Database(chosen), source)


def test_a_market_url_with_a_token_reads_the_market() -> None:
    chosen = settings(risk_market_url="http://market:8000", service_token=SecretStr("s" * 40))
    assert isinstance(correlation_source(chosen), MarketCorrelationSource)


def test_a_market_url_without_credentials_gives_no_source_instead_of_failing() -> None:
    assert correlation_source(settings(risk_market_url="http://market:8000")) is None


def test_a_file_without_its_schedule_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "bare.json"
    path.write_text(json.dumps({"windows": []}), encoding="utf-8")
    with pytest.raises(ValueError, match=r"meta\.request\.rolling"):
        FileCorrelationSource(path)


async def test_the_file_adapter_keeps_the_windows_inside_the_range(tmp_path: Path) -> None:
    path = make_correlation_file(tmp_path / "w.json", 8, 30, seed=2)
    source = FileCorrelationSource(path)
    every = await source.windows([], date(2015, 1, 1), date(2030, 1, 1), 60, 5)
    some = await source.windows([], every[5].start, every[9].end, 60, 5)
    assert [w.start for w in some] == [w.start for w in every[5:10]]
    with pytest.raises(PermanentCorrelationError, match="not 60 every 10"):
        await source.windows([], date(2015, 1, 1), date(2030, 1, 1), 60, 10)


def test_a_symbols_reason_is_its_diagonal_entry_else_its_first_entry() -> None:
    reasons = symbol_reasons(
        [
            {"row": "A", "column": "B", "reason": "insufficient_observations"},
            {"row": "B", "column": "B", "reason": "constant_series"},
            {"row": "A", "column": "C", "reason": "constant_series"},
        ]
    )
    assert reasons == {
        "A": "insufficient_observations",
        "B": "constant_series",
        "C": "constant_series",
    }


def test_a_window_turns_null_cells_into_nan_and_back_into_none() -> None:
    window = parse_window(
        {
            "start": "2020-01-02",
            "end": "2020-03-31",
            "n_obs": 60,
            "fingerprint": "f",
            "symbols": ["A", "B"],
            "matrix": [["1.00000000", None], [None, "1.00000000"]],
            "unavailable": [{"row": "A", "column": "B", "reason": "insufficient_observations"}],
        }
    )
    assert window.cells() == [[1.0, None], [None, 1.0]]
    assert window.reasons == {"A": "insufficient_observations", "B": "insufficient_observations"}
