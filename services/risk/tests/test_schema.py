"""The schema built by the migrations: it matches the models exactly, and the database itself
refuses what must never exist (C-FR-11, C-NFR-10). Every rule has a valid row that is accepted
and a refusal that names the constraint, tested with raw SQL on real PostgreSQL with
TimescaleDB, so no application code can be the reason a bad row is rejected."""

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import Any

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import MetaData, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from qs_risk import models
from qs_template.messaging import messaging_metadata

from .conftest import run

pytestmark = pytest.mark.db

Row = dict[str, Any]
JSON_COLUMNS = {"dropped"}
GRID = 200


# ---- helpers: raw SQL only, one transaction per statement ----


def _statement(table: str, values: Row) -> tuple[Any, Row]:
    marks = ", ".join(
        f"CAST(:{key} AS jsonb)" if key in JSON_COLUMNS else f":{key}" for key in values
    )
    params = {k: json.dumps(v) if k in JSON_COLUMNS else v for k, v in values.items()}
    # table and column names are literals from this file, never user input
    return text(f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks})"), params  # noqa: S608


def insert(url: str, table: str, values: Row) -> None:
    statement, params = _statement(table, values)

    async def work() -> None:
        engine = create_async_engine(url)
        try:
            async with engine.begin() as connection:
                await connection.execute(statement, params)
        finally:
            await engine.dispose()

    run(work())


def scalar(url: str, query: str, **params: Any) -> Any:
    async def work() -> Any:
        engine = create_async_engine(url)
        try:
            async with engine.connect() as connection:
                return (await connection.execute(text(query), params)).scalar_one()
        finally:
            await engine.dispose()

    return run(work())


def execute(url: str, query: str, **params: Any) -> None:
    async def work() -> None:
        engine = create_async_engine(url)
        try:
            async with engine.begin() as connection:
                await connection.execute(text(query), params)
        finally:
            await engine.dispose()

    run(work())


def refuses(url: str, table: str, values: Row, constraint: str) -> None:
    """The database refuses the row, and the error names the rule that refused it."""
    with pytest.raises(DBAPIError) as caught:
        insert(url, table, values)
    assert constraint in str(caught.value), str(caught.value)[:400]


# ---- valid rows, each a complete answer to its table ----


def analysis_row(**override: Any) -> Row:
    return {
        "id": uuid.uuid4(),
        "owner_id": uuid.uuid4(),
        "status": "queued",
        "instrument_ids": [uuid.uuid4() for _ in range(8)],
        "start_date": date(2015, 1, 2),
        "end_date": date(2026, 6, 30),
        "window_length": 60,
        "step": 5,
        "qs_quant_version": "0.2.0",
        "tda_code_version": "1",
        "idempotency_key": uuid.uuid4().hex,
    } | override


def window_row(analysis_id: uuid.UUID, seq: int = 0, **override: Any) -> Row:
    start = date(2015, 1, 2 + seq)
    return {
        "id": uuid.uuid4(),
        "analysis_id": analysis_id,
        "seq": seq,
        "start_date": start,
        "end_date": date(2015, 3, 31),
        "n_obs": 59,
        "source_fingerprint": "f" * 64,
        "symbols": [f"S{i:02d}" for i in range(1, 9)],
        "dropped": [],
    } | override


@dataclass
class World:
    """One valid analysis with two windows to hang artifact rows on."""

    url: str
    analysis_id: uuid.UUID
    window_id: uuid.UUID
    previous_window_id: uuid.UUID


def make_world(url: str) -> World:
    analysis = analysis_row()
    insert(url, "tda_analysis", analysis)
    first = window_row(analysis["id"], seq=0)
    second = window_row(analysis["id"], seq=1)
    insert(url, "tda_window", first)
    insert(url, "tda_window", second)
    return World(url, analysis["id"], second["id"], first["id"])


def distance_row(w: World, **o: Any) -> Row:
    return {"window_id": w.window_id, "condensed": [0.5] * 28} | o


def pair_row(w: World, **o: Any) -> Row:
    return {"window_id": w.window_id, "dim": 1, "idx": 0, "birth": 0.4, "death": 0.9} | o


def betti_row(w: World, **o: Any) -> Row:
    return {"window_id": w.window_id, "dim": 0, "counts": [1] * GRID} | o


def landscape_row(w: World, **o: Any) -> Row:
    return {"window_id": w.window_id, "levels": [[0.0] * GRID] * 5, "l1": 0.1, "l2": 0.05} | o


def score_row(w: World, **o: Any) -> Row:
    return {
        "window_id": w.window_id,
        "window_end": date(2015, 3, 31),
        "analysis_id": w.analysis_id,
        "score": 62.5,
        "reason": None,
    } | o


def transition_row(w: World, **o: Any) -> Row:
    return {
        "window_id": w.window_id,
        "previous_window_id": w.previous_window_id,
        "landscape_distance": 0.02,
        "threshold": 0.05,
        "flagged": False,
    } | o


# ---- the migrations and the models agree ----


def _combined_metadata() -> MetaData:
    combined = MetaData()
    for source in (models.metadata, messaging_metadata):
        for table in source.tables.values():
            table.to_metadata(combined)
    return combined


def _diff(connection: Connection) -> list[Any]:
    context = MigrationContext.configure(connection, opts={"compare_type": True})
    return list(compare_metadata(context, _combined_metadata()))


def test_models_match_the_migrations_exactly(migrated_database_url: str) -> None:
    async def work() -> list[Any]:
        engine = create_async_engine(migrated_database_url)
        try:
            async with engine.connect() as connection:
                return await connection.run_sync(_diff)
        finally:
            await engine.dispose()

    assert run(work()) == []


# ---- C-FR-11, C-NFR-10: the basket size is the database's rule too ----


def test_a_basket_of_7_is_refused_by_the_database(migrated_database_url: str) -> None:
    row = analysis_row(instrument_ids=[uuid.uuid4() for _ in range(7)])
    with pytest.raises(IntegrityError) as caught:
        insert(migrated_database_url, "tda_analysis", row)
    assert "tda_analysis_basket_size" in str(caught.value)


def test_a_basket_of_41_is_refused_by_the_database(migrated_database_url: str) -> None:
    row = analysis_row(instrument_ids=[uuid.uuid4() for _ in range(41)])
    with pytest.raises(IntegrityError) as caught:
        insert(migrated_database_url, "tda_analysis", row)
    assert "tda_analysis_basket_size" in str(caught.value)


def test_baskets_of_8_and_40_are_accepted(migrated_database_url: str) -> None:
    for size in (8, 40):
        row = analysis_row(instrument_ids=[uuid.uuid4() for _ in range(size)])
        insert(migrated_database_url, "tda_analysis", row)
        assert (
            scalar(
                migrated_database_url,
                "SELECT cardinality(instrument_ids) FROM tda_analysis WHERE id = :i",
                i=row["id"],
            )
            == size
        )


# ---- the database refuses bad rows, naming the rule ----

Build = Callable[[World], tuple[str, Row]]


def _analysis(**o: Any) -> Build:
    return lambda w: ("tda_analysis", analysis_row(**o))


def _window(**o: Any) -> Build:
    return lambda w: ("tda_window", window_row(w.analysis_id, **({"seq": 5} | o)))


def _duplicate_key(w: World) -> tuple[str, Row]:
    first = analysis_row(idempotency_key="same-key")
    insert(w.url, "tda_analysis", first)
    return "tda_analysis", analysis_row(owner_id=first["owner_id"], idempotency_key="same-key")


def _artifact(table: str, make: Callable[..., Row], **o: Any) -> Build:
    return lambda w: (table, make(w, **o))


REFUSALS: list[tuple[str, Build]] = [
    # tda_analysis
    ("tda_analysis_basket_size", _analysis(instrument_ids=[uuid.uuid4() for _ in range(7)])),
    ("tda_analysis_basket_size", _analysis(instrument_ids=[uuid.uuid4() for _ in range(41)])),
    ("tda_analysis_dates", _analysis(start_date=date(2020, 1, 1), end_date=date(2020, 1, 1))),
    ("tda_analysis_dates", _analysis(start_date=date(2021, 1, 1), end_date=date(2020, 1, 1))),
    ("tda_analysis_window_length", _analysis(window_length=19)),
    ("tda_analysis_step", _analysis(step=0)),
    ("tda_analysis_status", _analysis(status="done")),
    ("tda_analysis_failure_reason", _analysis(status="failed")),
    ("tda_analysis_idempotency", _duplicate_key),
    # tda_window
    ("tda_window_seq", _window(seq=0, start_date=date(2016, 1, 4), end_date=date(2016, 3, 31))),
    ("tda_window_start", _window(start_date=date(2015, 1, 2))),
    ("tda_window_dates", _window(start_date=date(2016, 1, 4), end_date=date(2016, 1, 4))),
    ("tda_window_dates", _window(start_date=date(2016, 3, 31), end_date=date(2016, 1, 4))),
    # artifacts
    ("persistence_diagram_dim", _artifact("persistence_diagram", pair_row, dim=2)),
    ("persistence_diagram_order", _artifact("persistence_diagram", pair_row, death=0.3)),
    ("betti_sequence_dim", _artifact("betti_sequence", betti_row, dim=2)),
    ("betti_sequence_length", _artifact("betti_sequence", betti_row, counts=[1] * 199)),
    (
        "persistence_landscape_shape",
        _artifact("persistence_landscape", landscape_row, levels=[[0.0] * GRID] * 4),
    ),
    (
        "persistence_landscape_shape",
        _artifact("persistence_landscape", landscape_row, levels=[[0.0] * 199] * 5),
    ),
    ("persistence_landscape_norms", _artifact("persistence_landscape", landscape_row, l1=-0.1)),
    ("persistence_landscape_norms", _artifact("persistence_landscape", landscape_row, l2=-0.1)),
    ("topological_risk_score_value", _artifact("topological_risk_score", score_row, score=100.5)),
    ("topological_risk_score_value", _artifact("topological_risk_score", score_row, score=-1.0)),
    ("topological_risk_score_value", _artifact("topological_risk_score", score_row, score=None)),
    (
        "topological_risk_score_value",
        _artifact("topological_risk_score", score_row, reason="insufficient history"),
    ),
    (
        "regime_transition_flag",
        _artifact("regime_transition", transition_row, threshold=None, flagged=True),
    ),
    # foreign keys
    ("tda_window_analysis", lambda w: ("tda_window", window_row(uuid.uuid4()))),
    (
        "distance_matrix_window",
        _artifact("distance_matrix", distance_row, window_id=uuid.uuid4()),
    ),
    (
        "topological_risk_score_tda_analysis",
        _artifact("topological_risk_score", score_row, analysis_id=uuid.uuid4()),
    ),
    (
        "regime_transition_previous_window",
        _artifact("regime_transition", transition_row, previous_window_id=uuid.uuid4()),
    ),
]


@pytest.mark.parametrize(
    ("constraint", "build"), REFUSALS, ids=[f"{i:02d}-{c}" for i, (c, _) in enumerate(REFUSALS)]
)
def test_the_database_refuses_the_bad_row_and_names_the_rule(
    migrated_database_url: str, constraint: str, build: Build
) -> None:
    w = make_world(migrated_database_url)
    table, values = build(w)
    refuses(migrated_database_url, table, values, constraint)


def test_every_constraint_in_the_schema_has_a_refusal_test() -> None:
    named = {
        str(constraint.name)
        for table in models.metadata.tables.values()
        if table.name != "job"
        for constraint in table.constraints
        if constraint.name and not str(constraint.name).endswith("_pk")
    }
    tested = {constraint for constraint, _ in REFUSALS}
    # The keys from an artifact to its window are built by one helper; one of them is tested
    untested = named - tested
    assert all(name.endswith("_window") for name in untested), untested
    assert "distance_matrix_window" in tested


# ---- valid rows are accepted, and deleting an analysis removes everything below it ----


def every_artifact(w: World) -> None:
    insert(w.url, "distance_matrix", distance_row(w))
    insert(w.url, "persistence_diagram", pair_row(w, dim=0, idx=0, birth=0.0, death=0.3))
    insert(w.url, "persistence_diagram", pair_row(w, dim=1, idx=0))
    insert(w.url, "betti_sequence", betti_row(w, dim=0))
    insert(w.url, "betti_sequence", betti_row(w, dim=1, counts=[0] * GRID))
    insert(w.url, "persistence_landscape", landscape_row(w))
    insert(w.url, "topological_risk_score", score_row(w))
    insert(
        w.url,
        "topological_risk_score",
        score_row(
            w,
            window_id=w.previous_window_id,
            window_end=date(2015, 3, 30),
            score=None,
            reason="insufficient history",
        ),
    )
    insert(w.url, "regime_transition", transition_row(w))


ARTIFACT_TABLES = (
    "distance_matrix",
    "persistence_diagram",
    "betti_sequence",
    "persistence_landscape",
    "topological_risk_score",
    "regime_transition",
)


def test_a_valid_analysis_with_every_artifact_inserts(migrated_database_url: str) -> None:
    url = migrated_database_url
    w = make_world(url)
    every_artifact(w)
    # a skipped window: its row and a null score with the reason
    skipped = window_row(
        w.analysis_id,
        seq=2,
        symbols=[f"S{i:02d}" for i in range(1, 8)],
        dropped=[{"symbol": "S08", "reason": "constant_series"}],
        skipped_reason="7 assets with a defined correlation, at least 8 needed",
    )
    insert(url, "tda_window", skipped)
    insert(
        url,
        "topological_risk_score",
        score_row(
            w,
            window_id=skipped["id"],
            window_end=date(2015, 4, 1),
            score=None,
            reason=skipped["skipped_reason"],
        ),
    )
    # a flagged transition has a threshold; a failed analysis has its reason
    insert(url, "tda_analysis", analysis_row(status="failed", failure_reason="market unavailable"))

    counts = {
        table: scalar(
            url,
            f"SELECT count(*) FROM {table} t JOIN tda_window w ON w.id = t.window_id"  # noqa: S608
            " WHERE w.analysis_id = :a",
            a=w.analysis_id,
        )
        for table in ARTIFACT_TABLES
    }
    assert counts == {
        "distance_matrix": 1,
        "persistence_diagram": 2,
        "betti_sequence": 2,
        "persistence_landscape": 1,
        "topological_risk_score": 3,
        "regime_transition": 1,
    }
    stored = scalar(url, "SELECT dropped FROM tda_window WHERE id = :i", i=skipped["id"])
    assert stored == [{"symbol": "S08", "reason": "constant_series"}]
    defaults = scalar(
        url,
        "SELECT json_build_array(status, grid_points, grid_max, windows_done)"
        " FROM tda_analysis WHERE id = :a",
        a=w.analysis_id,
    )
    assert defaults == ["queued", 200, 2.0, 0]


def test_deleting_an_analysis_deletes_its_windows_and_artifacts(
    migrated_database_url: str,
) -> None:
    url = migrated_database_url
    w = make_world(url)
    every_artifact(w)
    other = make_world(url)
    every_artifact(other)

    execute(url, "DELETE FROM tda_analysis WHERE id = :a", a=w.analysis_id)

    assert (
        scalar(url, "SELECT count(*) FROM tda_window WHERE analysis_id = :a", a=w.analysis_id) == 0
    )
    for table in ARTIFACT_TABLES:
        assert (
            scalar(
                url,
                f"SELECT count(*) FROM {table} WHERE window_id IN (:x, :y)",  # noqa: S608
                x=w.window_id,
                y=w.previous_window_id,
            )
            == 0
        ), table
    # the other analysis is untouched
    assert (
        scalar(url, "SELECT count(*) FROM tda_window WHERE analysis_id = :a", a=other.analysis_id)
        == 2
    )
    assert (
        scalar(
            url,
            "SELECT count(*) FROM topological_risk_score WHERE analysis_id = :a",
            a=other.analysis_id,
        )
        == 2
    )


def test_scores_are_a_hypertable(migrated_database_url: str) -> None:
    hypertables = scalar(
        migrated_database_url,
        "SELECT array_agg(hypertable_name::text) FROM timescaledb_information.hypertables",
    )
    assert hypertables == ["topological_risk_score"]
    dimension = scalar(
        migrated_database_url,
        "SELECT column_name::text FROM timescaledb_information.dimensions"
        " WHERE hypertable_name = 'topological_risk_score'",
    )
    assert dimension == "window_end"
