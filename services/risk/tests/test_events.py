"""The events the risk service writes (ADR 07, file 02 section 3.5): every sample matches its
schema, the schemas describe ``EventEnvelope.model_dump(mode="json")`` and refuse what they must,
and every payload the job writes to the outbox matches its schema."""

import copy
import json
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from pydantic import SecretStr
from sqlalchemy import text

from qs_risk.settings import RiskSettings
from qs_template import Database
from qs_template.events import EventEnvelope
from tests.support.analyses import analysed
from tests.support.correlations import make_correlation_file

EVENTS = Path(__file__).resolve().parents[3] / "contracts" / "events"
SAMPLES = EVENTS / "samples" / "risk"
SCHEMAS = {
    "tda.completed": "risk.tda.completed.v1.schema.json",
    "regime.transition": "risk.regime.transition.v1.schema.json",
}


def validator(event_type: str) -> Draft202012Validator:
    schema = json.loads((EVENTS / SCHEMAS[event_type]).read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def problems(event: dict[str, Any], event_type: str | None = None) -> list[str]:
    """Every reason ``event`` breaks the schema of ``event_type`` (its own by default)."""
    return [
        f"{'/'.join(str(p) for p in error.absolute_path) or '(event)'}: {error.message}"
        for error in validator(event_type or event["event_type"]).iter_errors(event)
    ]


def test_samples_match_the_schemas() -> None:
    samples = {
        path.name: json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(SAMPLES.glob("*.json"))
    }
    assert sorted(s["event_type"] for s in samples.values()) == sorted(SCHEMAS)  # one each

    for name, sample in samples.items():
        assert problems(sample) == [], name
        # the schema describes the envelope exactly as the service serialises it
        assert EventEnvelope.model_validate(sample).model_dump(mode="json") == sample, name
        # and refuses another event, and an event missing any one data field
        other = next(t for t in SCHEMAS if t != sample["event_type"])
        assert problems(sample, other), name
        for field in sample["data"]:
            broken = copy.deepcopy(sample)
            del broken["data"][field]
            assert problems(broken), (name, field)


@pytest.mark.db
async def test_the_payloads_the_job_writes_match_the_schemas(
    migrated_database_url: str, tmp_path: Path
) -> None:
    settings = RiskSettings(
        database_url=SecretStr(migrated_database_url),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        auth_jwks_url="http://127.0.0.1:1/jwks.json",
        content_hash="test-hash",
    )
    # a planted break, so the run writes both events (see test_tda_job)
    path = make_correlation_file(tmp_path / "break.json", 10, 120, seed=11, break_at=70)
    database = Database(settings)
    try:
        analysis_id = await analysed(database, settings, path)
        async with database.transaction() as session:
            events = (
                await session.execute(
                    text("SELECT event_type, payload FROM outbox WHERE message_key = :a"),
                    {"a": str(analysis_id)},
                )
            ).all()
    finally:
        await database.close()

    assert sorted(e.event_type for e in events) == ["regime.transition", "tda.completed"]
    for event in events:
        assert event.payload["event_type"] == event.event_type
        assert problems(event.payload) == [], event.event_type
