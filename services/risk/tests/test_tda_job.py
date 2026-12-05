"""The TDA job on a real database (C-FR-12, C-FR-13, C-FR-14, C-NFR-03, C-NFR-09, C-NFR-11):
every stage of every window is stored, reruns are identical, a crash resumes where it stopped
unless the market's data changed meanwhile, versions and fingerprints are recorded, a planted
regime change is flagged, completion is announced in the same transaction, and failures end
with a reason (ADR 07 D10), including a range that holds no window."""

import importlib.metadata
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import insert, select, text, update

from qs_risk.adapters.file_correlations import FileCorrelationSource
from qs_risk.adapters.market_client import JsonPoster
from qs_risk.adapters.market_correlations import MarketCorrelationSource
from qs_risk.analyses import reconcile
from qs_risk.jobs import job_queue
from qs_risk.models import job, tda_analysis
from qs_risk.ports import CorrelationSource
from qs_risk.settings import RiskSettings
from qs_risk.tda_job import KIND, make_handler
from qs_template import Database
from qs_template.errors import ServiceError
from qs_template.jobs import Job
from qs_template.service_client import ServiceClient
from tests.support.correlations import blank_assets, fingerprints, make_correlation_file

pytestmark = pytest.mark.db

N_ASSETS, N_WINDOWS = 10, 80
DROPPED_AT, SKIPPED_AT = 3, 7
SKIPPED = "7 assets with a defined correlation, at least 8 needed"


@dataclass
class World:
    database: Database
    settings: RiskSettings
    path: Path

    @property
    def source(self) -> FileCorrelationSource:
        return FileCorrelationSource(self.path)


@pytest.fixture
async def world(migrated_database_url: str, tmp_path: Path) -> AsyncIterator[World]:
    settings = RiskSettings(
        database_url=SecretStr(migrated_database_url),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        auth_jwks_url="http://127.0.0.1:1/jwks.json",
        content_hash="test-hash",
    )
    path = make_correlation_file(tmp_path / "windows.json", N_ASSETS, N_WINDOWS, seed=11)
    blank_assets(path, DROPPED_AT, ["S04"], "constant_series")
    blank_assets(path, SKIPPED_AT, ["S01", "S02", "S03"], "insufficient_observations")
    database = Database(settings)
    yield World(database, settings, path)
    await database.close()


async def new_analysis(w: World) -> tuple[uuid.UUID, uuid.UUID]:
    """A queued analysis and its job, as POST /tda/analyses leaves them."""
    analysis_id = uuid.uuid4()
    async with w.database.transaction() as session:
        await session.execute(
            insert(tda_analysis).values(
                id=analysis_id,
                owner_id=uuid.uuid4(),
                instrument_ids=[uuid.uuid4() for _ in range(N_ASSETS)],
                start_date=date(2015, 1, 1),
                end_date=date(2030, 12, 31),
                window_length=60,
                step=5,
                qs_quant_version=importlib.metadata.version("qs-quant"),
                tda_code_version="1",
                idempotency_key=uuid.uuid4().hex,
            )
        )
        submitted = await job_queue(w.settings).submit(
            session, KIND, {"analysis_id": str(analysis_id)}, idempotency_key=uuid.uuid4().hex
        )
        await session.execute(
            update(tda_analysis).where(tda_analysis.c.id == analysis_id).values(job_id=submitted.id)
        )
    return analysis_id, submitted.id


def as_job(analysis_id: uuid.UUID, attempt: int = 1) -> Job:
    return Job(uuid.uuid4(), KIND, {"analysis_id": str(analysis_id)}, attempt, "key")


async def no_report(progress: float) -> None:
    return None


async def run(w: World, analysis_id: uuid.UUID, source: CorrelationSource | None = None) -> Any:
    handler = make_handler(w.database, source or w.source, w.settings.job_max_attempts)
    return await handler(as_job(analysis_id), no_report)


async def rows(world: World, query: str, **params: Any) -> list[Any]:
    async with world.database.transaction() as session:
        return list((await session.execute(text(query), params)).all())


async def analysis(w: World, analysis_id: uuid.UUID) -> Any:
    found = await rows(w, "SELECT * FROM tda_analysis WHERE id = :a", a=analysis_id)
    return found[0]


async def stored(w: World, analysis_id: uuid.UUID) -> list[tuple[Any, ...]]:
    """Every value the job stored for each window, in order, without the generated ids."""
    windows = await rows(
        w,
        "SELECT id, seq, start_date, end_date, n_obs, source_fingerprint, symbols, dropped,"
        " skipped_reason FROM tda_window WHERE analysis_id = :a ORDER BY seq",
        a=analysis_id,
    )
    result = []
    for window in windows:
        wid = window.id
        distance = await rows(
            w, "SELECT condensed FROM distance_matrix WHERE window_id = :w", w=wid
        )
        pairs = await rows(
            w,
            "SELECT dim, idx, birth, death FROM persistence_diagram WHERE window_id = :w"
            " ORDER BY dim, idx",
            w=wid,
        )
        betti = await rows(
            w, "SELECT dim, counts FROM betti_sequence WHERE window_id = :w ORDER BY dim", w=wid
        )
        landscape = await rows(
            w, "SELECT levels, l1, l2 FROM persistence_landscape WHERE window_id = :w", w=wid
        )
        score = await rows(
            w,
            "SELECT window_end, score, reason FROM topological_risk_score WHERE window_id = :w",
            w=wid,
        )
        transition = await rows(
            w,
            "SELECT p.seq, t.landscape_distance, t.threshold, t.flagged FROM regime_transition t"
            " JOIN tda_window p ON p.id = t.previous_window_id WHERE t.window_id = :w",
            w=wid,
        )
        result.append(
            (
                tuple(window)[1:],
                [tuple(r) for r in distance],
                [tuple(r) for r in pairs],
                [tuple(r) for r in betti],
                [tuple(r) for r in landscape],
                [tuple(r) for r in score],
                [tuple(r) for r in transition],
            )
        )
    return result


async def test_every_window_stores_every_stage(world: World) -> None:
    analysis_id, _ = await new_analysis(world)

    assert await run(world, analysis_id) == {"status": "succeeded", "windows": N_WINDOWS}

    row = await analysis(world, analysis_id)
    assert (row.status, row.windows_total, row.windows_done) == ("succeeded", N_WINDOWS, N_WINDOWS)
    assert row.symbols == [f"S{i:02d}" for i in range(1, N_ASSETS + 1)]
    assert row.finished_at is not None
    windows = await stored(world, analysis_id)
    assert [w[0][0] for w in windows] == list(range(N_WINDOWS))
    for seq, (window, distance, pairs, betti, landscape, score, _) in enumerate(windows):
        if seq == SKIPPED_AT:
            # only its row and a null score with the reason
            assert window[-1] == SKIPPED
            assert window[5] == [f"S{i:02d}" for i in range(4, N_ASSETS + 1)]
            assert (distance, pairs, betti, landscape) == ([], [], [], [])
            assert [(s[1], s[2]) for s in score] == [(None, SKIPPED)]
            continue
        kept = N_ASSETS - 1 if seq == DROPPED_AT else N_ASSETS
        assert window[-1] is None
        assert len(distance) == 1 and len(distance[0][0]) == kept * (kept - 1) // 2
        assert len([p for p in pairs if p[0] == 0]) == kept - 1  # one merge per asset but one
        assert [b[0] for b in betti] == [0, 1] and all(len(b[1]) == 200 for b in betti)
        assert len(landscape) == 1 and len(landscape[0][0]) == 5
        assert len(score) == 1
    dropped = windows[DROPPED_AT][0]
    assert dropped[6] == [{"symbol": "S04", "reason": "constant_series"}]
    assert "S04" not in dropped[5]
    # the first 51 windows have too little history for a score; later ones mostly have one
    scores = [w[5][0] for w in windows]
    assert all(s[2] in ("insufficient history", SKIPPED) for s in scores[:51])
    assert any(s[1] is not None and 0 <= s[1] <= 100 for s in scores[51:])
    # a transition for every window whose window before was analysed too (D7); a threshold
    # once 52 earlier distances exist
    earlier = 0
    for seq, window in enumerate(windows):
        transition = window[6]
        if seq == 0 or SKIPPED_AT in (seq, seq - 1):
            assert transition == []
            continue
        assert len(transition) == 1
        previous_seq, distance, threshold, flagged = transition[0]
        assert previous_seq == seq - 1 and distance >= 0
        assert (threshold is None) == (earlier < 52)
        assert flagged == (threshold is not None and distance > threshold)
        earlier += 1


async def test_a_rerun_stores_identical_rows(world: World) -> None:
    first, _ = await new_analysis(world)
    second, _ = await new_analysis(world)
    await run(world, first)
    await run(world, second)

    assert await stored(world, first) == await stored(world, second)


async def test_a_crash_after_window_5_resumes_at_window_6_with_the_same_result(
    world: World,
) -> None:
    clean, _ = await new_analysis(world)
    await run(world, clean)

    crashed, _ = await new_analysis(world)

    async def crash_after_window_5(progress: float) -> None:
        if round(progress * N_WINDOWS) == 6:  # windows 0 to 5 are stored
            raise RuntimeError("the worker died")

    handler = make_handler(world.database, world.source, world.settings.job_max_attempts)
    with pytest.raises(RuntimeError, match="the worker died"):
        await handler(as_job(crashed, attempt=1), crash_after_window_5)
    before = await rows(
        world, "SELECT seq, id FROM tda_window WHERE analysis_id = :a ORDER BY seq", a=crashed
    )
    assert [r.seq for r in before] == list(range(6))
    assert (await analysis(world, crashed)).windows_done == 6

    await handler(as_job(crashed, attempt=2), no_report)

    after = await rows(
        world, "SELECT seq, id FROM tda_window WHERE analysis_id = :a ORDER BY seq", a=crashed
    )
    assert after[:6] == before  # the stored windows were kept, not computed again
    assert (await analysis(world, crashed)).status == "succeeded"
    assert await stored(world, crashed) == await stored(world, clean)


async def test_versions_and_fingerprints_are_recorded(world: World) -> None:
    analysis_id, _ = await new_analysis(world)
    await run(world, analysis_id)

    row = await analysis(world, analysis_id)
    assert row.qs_quant_version == importlib.metadata.version("qs-quant")
    assert row.tda_code_version == "1"
    found = await rows(
        world,
        "SELECT source_fingerprint FROM tda_window WHERE analysis_id = :a ORDER BY seq",
        a=analysis_id,
    )
    assert [r.source_fingerprint for r in found] == fingerprints(world.path)


async def test_completion_writes_one_tda_completed_event_in_the_same_transaction(
    world: World,
) -> None:
    analysis_id, _ = await new_analysis(world)
    await run(world, analysis_id)
    await run(world, analysis_id)  # K1 running it again after success adds nothing

    events = await rows(
        world,
        "SELECT event_type, topic, payload, created_at FROM outbox WHERE message_key = :a"
        " AND event_type = 'tda.completed'",
        a=str(analysis_id),
    )
    assert len(events) == 1
    event = events[0]
    assert (event.event_type, event.topic) == ("tda.completed", "quantsim.risk.tda_analysis")
    flagged = await rows(
        world,
        "SELECT count(*) AS n FROM regime_transition t JOIN tda_window w ON w.id = t.window_id"
        " WHERE w.analysis_id = :a AND t.flagged",
        a=analysis_id,
    )
    last = await rows(
        world,
        "SELECT score FROM topological_risk_score WHERE analysis_id = :a"
        " ORDER BY window_end DESC LIMIT 1",
        a=analysis_id,
    )
    assert event.payload["data"] == {
        "analysis_id": str(analysis_id),
        "windows": N_WINDOWS,
        "skipped": 1,
        "flagged": flagged[0].n,
        "last_score": last[0].score,
        "qs_quant_version": importlib.metadata.version("qs-quant"),
        "tda_code_version": "1",
    }
    # now() is the transaction's start time: equal times mean one transaction
    assert event.created_at == (await analysis(world, analysis_id)).finished_at


async def test_a_planted_regime_change_is_flagged_within_2_windows(
    world: World, tmp_path: Path
) -> None:
    # Fixed matrices: one-factor before window 70, a loop from window 70 on, so every
    # landscape distance is zero except window 70's
    path = make_correlation_file(tmp_path / "break.json", N_ASSETS, 120, seed=11, break_at=70)
    analysis_id, _ = await new_analysis(world)

    await run(world, analysis_id, FileCorrelationSource(path))

    found = await rows(
        world,
        "SELECT w.seq, w.id, w.end_date, p.seq AS previous_seq, t.landscape_distance,"
        " t.threshold, t.flagged FROM regime_transition t"
        " JOIN tda_window w ON w.id = t.window_id"
        " JOIN tda_window p ON p.id = t.previous_window_id"
        " WHERE w.analysis_id = :a ORDER BY w.seq",
        a=analysis_id,
    )
    assert [r.seq for r in found] == list(range(1, 120))
    assert all(r.previous_seq == r.seq - 1 for r in found)
    assert [r.seq for r in found if r.flagged] == [70]  # exactly one flag, at the break
    assert all(r.threshold is None for r in found if r.seq <= 52)  # never in the first 52
    assert all(r.threshold is not None for r in found if r.seq > 52)
    assert all(r.landscape_distance == 0.0 for r in found if r.seq != 70)
    flagged = found[69]
    assert flagged.seq == 70 and flagged.landscape_distance > 0.0 and flagged.threshold == 0.0

    events = await rows(
        world,
        "SELECT topic, payload FROM outbox WHERE message_key = :a"
        " AND event_type = 'regime.transition'",
        a=str(analysis_id),
    )
    assert len(events) == 1
    assert events[0].topic == "quantsim.risk.tda_analysis"
    assert events[0].payload["data"] == {
        "analysis_id": str(analysis_id),
        "window_id": str(flagged.id),
        "window_end": flagged.end_date.isoformat(),
        "landscape_distance": flagged.landscape_distance,
        "threshold": flagged.threshold,
    }
    completed = await rows(
        world,
        "SELECT payload FROM outbox WHERE message_key = :a AND event_type = 'tda.completed'",
        a=str(analysis_id),
    )
    assert completed[0].payload["data"]["flagged"] == 1


async def test_a_resume_after_the_market_data_changed_fails_instead_of_mixing_two_versions(
    world: World, tmp_path: Path
) -> None:
    analysis_id, _ = await new_analysis(world)

    async def crash_after_window_5(progress: float) -> None:
        if round(progress * N_WINDOWS) == 6:  # windows 0 to 5 are stored
            raise RuntimeError("the worker died")

    handler = make_handler(world.database, world.source, world.settings.job_max_attempts)
    with pytest.raises(RuntimeError, match="the worker died"):
        await handler(as_job(analysis_id, attempt=1), crash_after_window_5)
    before = await stored(world, analysis_id)
    # The same dates with other values, and fewer windows: every fingerprint differs
    changed = make_correlation_file(tmp_path / "changed.json", N_ASSETS, 70, seed=12)
    retry = make_handler(
        world.database, FileCorrelationSource(changed), world.settings.job_max_attempts
    )

    result = await retry(as_job(analysis_id, attempt=2), no_report)

    reason = (
        "the market's correlations changed after 6 windows were stored (window 0 differs);"
        " start a new analysis"
    )
    assert result == {"status": "failed", "reason": reason}
    row = await analysis(world, analysis_id)
    assert (row.status, row.failure_reason) == ("failed", reason)
    assert row.windows_total == N_WINDOWS  # the changed fetch's total was not kept
    assert await stored(world, analysis_id) == before  # nothing from the changed data
    completed = await rows(
        world,
        "SELECT 1 FROM outbox WHERE message_key = :a AND event_type = 'tda.completed'",
        a=str(analysis_id),
    )
    assert completed == []


async def test_a_range_shorter_than_one_window_fails_the_analysis_with_a_reason(
    world: World,
) -> None:
    analysis_id, _ = await new_analysis(world)
    async with world.database.transaction() as session:
        await session.execute(
            update(tda_analysis)
            .where(tda_analysis.c.id == analysis_id)
            .values(start_date=date(2015, 1, 2), end_date=date(2015, 2, 27))  # 39 sessions
        )

    result = await run(world, analysis_id)

    reason = "no correlation windows: the range holds fewer than 60 sessions the instruments share"
    assert result == {"status": "failed", "reason": reason}
    row = await analysis(world, analysis_id)
    assert (row.status, row.failure_reason) == ("failed", reason)
    assert row.finished_at is not None
    assert await stored(world, analysis_id) == []
    completed = await rows(
        world,
        "SELECT 1 FROM outbox WHERE message_key = :a AND event_type = 'tda.completed'",
        a=str(analysis_id),
    )
    assert completed == []


async def test_an_unexpected_error_on_every_attempt_fails_the_analysis_with_its_type(
    world: World,
) -> None:
    async def broken(progress: float) -> None:
        raise RuntimeError("disk full")

    handler = make_handler(world.database, world.source, max_attempts=3)
    analysis_id, _ = await new_analysis(world)

    for attempt in (1, 2, 3):  # as K1 would run it
        with pytest.raises(RuntimeError, match="disk full"):
            await handler(as_job(analysis_id, attempt), broken)
        row = await analysis(world, analysis_id)
        if attempt < 3:
            assert (row.status, row.failure_reason) == ("running", None)

    assert (row.status, row.failure_reason) == (
        "failed",
        "failed after 3 attempts: RuntimeError: disk full",
    )
    assert row.finished_at is not None


class Token:
    async def token(self) -> str:
        return "service-token"


async def no_sleep(_: float) -> None:
    return None


async def test_a_market_answering_503_on_every_attempt_fails_the_analysis_with_a_reason(
    world: World,
) -> None:
    def down(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    client = ServiceClient(
        "http://market:8000",
        caller="risk",
        tokens=Token(),
        transport=httpx.MockTransport(down),
        sleep=no_sleep,
    )
    source = MarketCorrelationSource(JsonPoster(client))
    handler = make_handler(world.database, source, max_attempts=3)
    analysis_id, _ = await new_analysis(world)

    for attempt in (1, 2, 3):  # as K1 would run it
        with pytest.raises(ServiceError):
            await handler(as_job(analysis_id, attempt), no_report)
        row = await analysis(world, analysis_id)
        if attempt < 3:
            assert (row.status, row.failure_reason) == ("running", None)

    assert row.status == "failed"
    assert row.failure_reason.startswith("market unavailable after 3 attempts: ")
    assert row.finished_at is not None


async def test_a_refusal_by_the_market_fails_the_analysis_at_once(world: World) -> None:
    analysis_id, _ = await new_analysis(world)
    async with world.database.transaction() as session:
        await session.execute(
            update(tda_analysis).where(tda_analysis.c.id == analysis_id).values(step=10)
        )

    result = await run(world, analysis_id)  # the file holds windows every 5 sessions

    assert result["status"] == "failed"
    row = await analysis(world, analysis_id)
    assert row.status == "failed" and "not 60 every 10" in row.failure_reason


async def test_a_job_failed_by_k1_shows_the_analysis_as_failed(world: World) -> None:
    analysis_id, job_id = await new_analysis(world)
    healthy_id, _ = await new_analysis(world)
    async with world.database.transaction() as session:
        await session.execute(
            update(tda_analysis)
            .where(tda_analysis.c.id.in_([analysis_id, healthy_id]))
            .values(status="running")
        )
        await session.execute(
            update(job)
            .where(job.c.id == job_id)
            .values(status="failed", error="the lease expired on the last allowed attempt")
        )

    async with world.database.transaction() as session:
        row = (
            await session.execute(select(tda_analysis).where(tda_analysis.c.id == analysis_id))
        ).one()
        seen = await reconcile(session, row._mapping)
        healthy = (
            await session.execute(select(tda_analysis).where(tda_analysis.c.id == healthy_id))
        ).one()
        untouched = await reconcile(session, healthy._mapping)

    assert seen["status"] == "failed"
    assert seen["failure_reason"] == "the lease expired on the last allowed attempt"
    stored_row = await analysis(world, analysis_id)
    assert (stored_row.status, stored_row.failure_reason) == (
        "failed",
        "the lease expired on the last allowed attempt",
    )
    assert untouched["status"] == "running"
