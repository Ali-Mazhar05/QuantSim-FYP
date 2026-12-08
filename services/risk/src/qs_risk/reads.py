"""The queries behind the TDA read API: every value comes from a stored row (C-FR-16).

The routes in ``api_tda`` call these with the request's session; nothing here commits, except that
:func:`qs_risk.analyses.reconcile` may correct a stale status in the same transaction.
"""

import uuid
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from qs_risk.analyses import reconcile
from qs_risk.domain.tda.filtration import complex_at
from qs_risk.models import (
    betti_sequence,
    distance_matrix,
    persistence_diagram,
    persistence_landscape,
    regime_transition,
    tda_analysis,
    tda_window,
    topological_risk_score,
)
from qs_risk.paging import (
    decode_analysis_cursor,
    decode_window_cursor,
    encode_analysis_cursor,
    encode_window_cursor,
)
from qs_risk.schemas import (
    AnalysisCounts,
    AnalysisOut,
    AnalysisPage,
    BettiOut,
    ComplexOut,
    DiagramOut,
    DistanceOut,
    DroppedOut,
    LandscapeOut,
    LoopOut,
    ScoreOut,
    TransitionOut,
    WindowOut,
    WindowPage,
)
from qs_template.errors import ServiceError

NOT_FOUND = "urn:quantsim:problem:not-found"
NOT_READY = "urn:quantsim:problem:analysis-not-ready"


def not_found(what: str) -> ServiceError:
    return ServiceError(
        404, f"{what} not found", f"No {what.lower()} has this id.", type_=NOT_FOUND
    )


async def _counts(
    session: AsyncSession, ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, AnalysisCounts]:
    found = {i: AnalysisCounts(windows=0, skipped=0, flagged=0) for i in ids}
    if not ids:
        return found
    windows = await session.execute(
        select(
            tda_window.c.analysis_id,
            func.count().label("windows"),
            func.count(tda_window.c.skipped_reason).label("skipped"),
        )
        .where(tda_window.c.analysis_id.in_(ids))
        .group_by(tda_window.c.analysis_id)
    )
    for row in windows:
        found[row.analysis_id] = AnalysisCounts(windows=row.windows, skipped=row.skipped, flagged=0)
    flagged = await session.execute(
        select(tda_window.c.analysis_id, func.count().label("flagged"))
        .select_from(
            regime_transition.join(tda_window, tda_window.c.id == regime_transition.c.window_id)
        )
        .where(tda_window.c.analysis_id.in_(ids), regime_transition.c.flagged)
        .group_by(tda_window.c.analysis_id)
    )
    for row in flagged:
        found[row.analysis_id] = found[row.analysis_id].model_copy(update={"flagged": row.flagged})
    return found


def _analysis_out(row: Mapping[str, Any], counts: AnalysisCounts) -> AnalysisOut:
    return AnalysisOut(
        id=row["id"],
        owner_id=row["owner_id"],
        status=row["status"],
        failure_reason=row["failure_reason"],
        instrument_ids=list(row["instrument_ids"]),
        symbols=None if row["symbols"] is None else list(row["symbols"]),
        start=row["start_date"],
        end=row["end_date"],
        window_length=row["window_length"],
        step=row["step"],
        grid_points=row["grid_points"],
        grid_max=row["grid_max"],
        qs_quant_version=row["qs_quant_version"],
        tda_code_version=row["tda_code_version"],
        job_id=row["job_id"],
        windows_total=row["windows_total"],
        windows_done=row["windows_done"],
        counts=counts,
        created_at=row["created_at"],
        finished_at=row["finished_at"],
    )


async def analysis_row(session: AsyncSession, analysis_id: uuid.UUID) -> dict[str, Any]:
    """The analysis as it really stands (reconciled with its job); 404 when unknown."""
    row = (
        await session.execute(select(tda_analysis).where(tda_analysis.c.id == analysis_id))
    ).first()
    if row is None:
        raise not_found("Analysis")
    return await reconcile(session, row._mapping)


async def get_analysis(session: AsyncSession, analysis_id: uuid.UUID) -> AnalysisOut:
    row = await analysis_row(session, analysis_id)
    counts = await _counts(session, [analysis_id])
    return _analysis_out(row, counts[analysis_id])


async def list_analyses(session: AsyncSession, cursor: str | None, limit: int) -> AnalysisPage:
    query = select(tda_analysis).order_by(
        tda_analysis.c.created_at.desc(), tda_analysis.c.id.desc()
    )
    if cursor is not None:
        created_at, last_id = decode_analysis_cursor(cursor)
        query = query.where(
            tuple_(tda_analysis.c.created_at, tda_analysis.c.id) < tuple_(created_at, last_id)
        )
    rows = (await session.execute(query.limit(limit + 1))).all()
    page = [await reconcile(session, row._mapping) for row in rows[:limit]]
    counts = await _counts(session, [row["id"] for row in page])
    items = [_analysis_out(row, counts[row["id"]]) for row in page]
    following = None
    if len(rows) > limit:
        last = page[-1]
        created: datetime = last["created_at"]
        following = encode_analysis_cursor(created, last["id"])
    return AnalysisPage(items=items, next_cursor=following)


async def list_windows(
    session: AsyncSession, analysis_id: uuid.UUID, cursor: str | None, limit: int
) -> WindowPage:
    await analysis_row(session, analysis_id)
    query = (
        select(
            tda_window,
            topological_risk_score.c.score,
            topological_risk_score.c.reason.label("score_reason"),
        )
        .select_from(
            tda_window.outerjoin(
                topological_risk_score, topological_risk_score.c.window_id == tda_window.c.id
            )
        )
        .where(tda_window.c.analysis_id == analysis_id)
        .order_by(tda_window.c.seq)
    )
    if cursor is not None:
        query = query.where(tda_window.c.seq > decode_window_cursor(cursor))
    rows = (await session.execute(query.limit(limit + 1))).all()
    items = [
        WindowOut(
            id=row.id,
            seq=row.seq,
            start=row.start_date,
            end=row.end_date,
            n_obs=row.n_obs,
            fingerprint=row.source_fingerprint,
            symbols=list(row.symbols),
            dropped=[DroppedOut(**d) for d in row.dropped],
            skipped_reason=row.skipped_reason,
            score=row.score,
            score_reason=row.score_reason,
        )
        for row in rows[:limit]
    ]
    following = encode_window_cursor(items[-1].seq) if len(rows) > limit else None
    return WindowPage(items=items, next_cursor=following)


async def _analysed_window(
    session: AsyncSession, analysis_id: uuid.UUID, window_id: uuid.UUID
) -> tuple[dict[str, Any], Any]:
    """The analysis and one of its windows that was analysed: 404 for an unknown analysis or a
    window of another analysis, 409 for a skipped window, which has no artifacts."""
    analysis = await analysis_row(session, analysis_id)
    window = (
        await session.execute(
            select(tda_window).where(
                tda_window.c.id == window_id, tda_window.c.analysis_id == analysis_id
            )
        )
    ).first()
    if window is None:
        raise not_found("Window")
    if window.skipped_reason is not None:
        raise ServiceError(
            409,
            "Window not analysed",
            f"This window was skipped: {window.skipped_reason}.",
            type_=NOT_READY,
        )
    return analysis, window


def _grid(analysis: Mapping[str, Any]) -> list[float]:
    grid: list[float] = np.linspace(0.0, analysis["grid_max"], analysis["grid_points"]).tolist()
    return grid


async def _distance_matrix(
    session: AsyncSession, window_id: uuid.UUID, n: int
) -> np.ndarray[Any, np.dtype[np.float64]]:
    """The full n x n matrix, rebuilt from the stored upper triangle."""
    condensed = (
        await session.execute(
            select(distance_matrix.c.condensed).where(distance_matrix.c.window_id == window_id)
        )
    ).scalar_one_or_none()
    if condensed is None:
        raise not_found("Distance matrix")
    distance = np.zeros((n, n), dtype=np.float64)
    distance[np.triu_indices(n, k=1)] = np.asarray(condensed, dtype=np.float64)
    result: np.ndarray[Any, np.dtype[np.float64]] = distance + distance.T
    return result


async def get_distance(
    session: AsyncSession, analysis_id: uuid.UUID, window_id: uuid.UUID
) -> DistanceOut:
    _, window = await _analysed_window(session, analysis_id, window_id)
    distance = await _distance_matrix(session, window_id, len(window.symbols))
    return DistanceOut(
        window_id=window_id,
        symbols=list(window.symbols),
        distance=distance.tolist(),
        correlation=(1.0 - distance**2 / 2.0).tolist(),
    )


async def get_complex(
    session: AsyncSession, analysis_id: uuid.UUID, window_id: uuid.UUID, scale: float
) -> ComplexOut:
    """The complex at ``scale``, computed from the stored distance matrix by the domain's
    :func:`complex_at`: the only read that computes, and it computes from a stored row."""
    _, window = await _analysed_window(session, analysis_id, window_id)
    distance = await _distance_matrix(session, window_id, len(window.symbols))
    shape = complex_at(distance, scale)
    return ComplexOut(
        window_id=window_id,
        scale=scale,
        symbols=list(window.symbols),
        edges=[list(edge) for edge in shape.edges],
        triangles=[list(triangle) for triangle in shape.triangles],
        components=shape.components,
        loops=[
            LoopOut(birth=loop.birth, death=loop.death, cycle=list(loop.cycle))
            for loop in shape.loops
        ],
    )


async def get_diagram(
    session: AsyncSession, analysis_id: uuid.UUID, window_id: uuid.UUID
) -> DiagramOut:
    await _analysed_window(session, analysis_id, window_id)
    rows = (
        await session.execute(
            select(
                persistence_diagram.c.dim, persistence_diagram.c.birth, persistence_diagram.c.death
            )
            .where(persistence_diagram.c.window_id == window_id)
            .order_by(persistence_diagram.c.dim, persistence_diagram.c.idx)
        )
    ).all()
    pairs: dict[int, list[list[float]]] = {0: [], 1: []}
    for row in rows:
        pairs[row.dim].append([row.birth, row.death])
    return DiagramOut(window_id=window_id, h0=pairs[0], h1=pairs[1], h0_essential=1)


async def get_betti(
    session: AsyncSession, analysis_id: uuid.UUID, window_id: uuid.UUID
) -> BettiOut:
    analysis, _ = await _analysed_window(session, analysis_id, window_id)
    rows = (
        await session.execute(
            select(betti_sequence.c.dim, betti_sequence.c.counts).where(
                betti_sequence.c.window_id == window_id
            )
        )
    ).all()
    counts = {row.dim: list(row.counts) for row in rows}
    if set(counts) != {0, 1}:
        raise not_found("Betti curve")
    return BettiOut(window_id=window_id, grid=_grid(analysis), beta0=counts[0], beta1=counts[1])


async def get_landscape(
    session: AsyncSession, analysis_id: uuid.UUID, window_id: uuid.UUID
) -> LandscapeOut:
    analysis, _ = await _analysed_window(session, analysis_id, window_id)
    row = (
        await session.execute(
            select(persistence_landscape).where(persistence_landscape.c.window_id == window_id)
        )
    ).first()
    if row is None:
        raise not_found("Landscape")
    return LandscapeOut(
        window_id=window_id,
        grid=_grid(analysis),
        levels=[list(level) for level in row.levels],
        l1=row.l1,
        l2=row.l2,
    )


async def list_scores(session: AsyncSession, analysis_id: uuid.UUID) -> list[ScoreOut]:
    await analysis_row(session, analysis_id)
    rows = (
        await session.execute(
            select(topological_risk_score)
            .where(topological_risk_score.c.analysis_id == analysis_id)
            .order_by(topological_risk_score.c.window_end)
        )
    ).all()
    return [
        ScoreOut(window_id=r.window_id, window_end=r.window_end, score=r.score, reason=r.reason)
        for r in rows
    ]


async def list_transitions(session: AsyncSession, analysis_id: uuid.UUID) -> list[TransitionOut]:
    await analysis_row(session, analysis_id)
    rows = (
        await session.execute(
            select(regime_transition, tda_window.c.end_date)
            .select_from(
                regime_transition.join(tda_window, tda_window.c.id == regime_transition.c.window_id)
            )
            .where(tda_window.c.analysis_id == analysis_id)
            .order_by(tda_window.c.end_date)
        )
    ).all()
    return [
        TransitionOut(
            window_id=r.window_id,
            window_end=r.end_date,
            landscape_distance=r.landscape_distance,
            threshold=r.threshold,
            flagged=r.flagged,
        )
        for r in rows
    ]
