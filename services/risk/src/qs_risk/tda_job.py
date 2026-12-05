"""The TDA analysis job (ADR 07): fetch the correlation windows, then run every stage of the
pipeline on each window and store it.

Each window is written in one transaction: the window row and, unless it is skipped, its distance
matrix, persistence pairs, Betti curves, landscape and score, and its regime transition when the
window before it was analysed too (D7), with a ``regime.transition`` event when it is flagged. A
skipped window writes only its row and a score of null with the skipped reason. So a crashed job
resumes at the first window not yet stored, reading the stored landscapes back, and a reader never
sees half a window. The end of the analysis and its ``tda.completed`` event are one transaction
too.

Failures (ADR 07 D10): a request the market refuses for good fails the analysis with the market's
detail and is not retried, and so does a range that holds no window, or a resumed analysis whose
stored windows no longer match the market's. Anything else is raised, so K1 runs the job again;
on the last attempt the analysis is first marked failed with the reason.
"""

import importlib.metadata
import time
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray
from sqlalchemy import func, insert, select, update

from qs_risk.analyses import fail_analysis
from qs_risk.domain.tda import GRID, TDA_CODE_VERSION
from qs_risk.domain.tda.betti import betti_curve
from qs_risk.domain.tda.distance import clean_window, correlation_distance
from qs_risk.domain.tda.landscape import landscape_distance, landscapes, norms
from qs_risk.domain.tda.persistence import rips_diagrams
from qs_risk.domain.tda.score import Score, score_at
from qs_risk.domain.tda.transition import LOOKBACK, Transition, transitions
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
from qs_risk.ports import (
    CorrelationChanged,
    CorrelationSource,
    CorrelationWindow,
    PermanentCorrelationError,
)
from qs_template import Database
from qs_template.errors import ServiceError
from qs_template.events import EventEnvelope
from qs_template.jobs import Handler, Job, ProgressReporter
from qs_template.logging import get_logger
from qs_template.messaging import add_event

log = get_logger(__name__)

KIND = "tda.analysis"
COMPLETED = "tda.completed"
REGIME = "regime.transition"
FINISHED = ("succeeded", "failed")
# Errors from reaching the market: transient, retried by K1
MARKET_ERRORS = (ServiceError, OSError, TimeoutError, CorrelationChanged)


class StoredWindowsChanged(Exception):
    """A resumed analysis's stored windows differ from the windows fetched again: the market's
    data changed between attempts. Retrying cannot help, and storing the rest would mix two
    versions of the data in one analysis."""


def qs_quant_version() -> str:
    """The installed qs-quant, stored on every analysis (ADR 07 D9, C-NFR-09)."""
    return importlib.metadata.version("qs-quant")


class _History:
    """What the windows stored so far mean for the next one: their L1 norms and skipped reasons
    for the score (D6), and their landscape distances and the last landscape for the
    transition (D7)."""

    def __init__(self) -> None:
        self.l1: list[float | None] = []
        self.skipped: list[str | None] = []
        self.distances: list[float | None] = []
        self.previous: tuple[uuid.UUID, NDArray[np.float64]] | None = None

    def score(self, l1: float | None, skipped: str | None, step: int) -> Score:
        self.l1.append(l1)
        self.skipped.append(skipped)
        return score_at(self.l1, step, self.skipped, len(self.l1) - 1)

    def transition(
        self, window_id: uuid.UUID, levels: NDArray[np.float64] | None
    ) -> tuple[uuid.UUID, Transition] | None:
        """The window's distance from the window before and its flag, with the window before's
        id; ``None`` when either window was skipped (``levels`` is ``None`` for a skipped
        window). The threshold uses the last ``LOOKBACK`` distances, exactly as
        :func:`transitions` does over the whole series."""
        previous = self.previous
        self.previous = None if levels is None else (window_id, levels)
        distance = (
            None
            if previous is None or levels is None
            else landscape_distance(previous[1], levels, GRID)
        )
        earlier = [d for d in self.distances if d is not None][-LOOKBACK:]
        self.distances.append(distance)
        if previous is None or distance is None:
            return None
        found = transitions([*earlier, distance])[-1]
        return None if found is None else (previous[0], found)


def make_handler(database: Database, source: CorrelationSource, max_attempts: int) -> Handler:
    """The job function of kind ``tda.analysis``. Its payload is ``{"analysis_id": ...}``."""

    async def handle(job: Job, report: ProgressReporter) -> Mapping[str, Any]:
        analysis_id = uuid.UUID(str(job.payload["analysis_id"]))
        began = time.perf_counter()
        async with database.transaction() as session:
            row = (
                await session.execute(
                    select(tda_analysis).where(tda_analysis.c.id == analysis_id).with_for_update()
                )
            ).first()
            if row is None:
                raise RuntimeError(f"analysis {analysis_id} has no row")
            if row.status in FINISHED:  # the queue ran it again after the outcome was recorded
                return {"status": row.status}
            await session.execute(
                update(tda_analysis)
                .where(tda_analysis.c.id == analysis_id)
                .values(status="running")
            )
        try:
            windows = await source.windows(
                row.instrument_ids, row.start_date, row.end_date, row.window_length, row.step
            )
        except PermanentCorrelationError as refusal:
            await fail_analysis(database, analysis_id, str(refusal))
            log.warning("tda analysis refused", analysis_id=str(analysis_id), reason=str(refusal))
            return {"status": "failed", "reason": str(refusal)}
        except MARKET_ERRORS as error:
            if job.attempt >= max_attempts:
                reason = f"market unavailable after {max_attempts} attempts: {_detail(error)}"
                await fail_analysis(database, analysis_id, reason)
            raise
        if not windows:
            reason = (
                f"no correlation windows: the range holds fewer than {row.window_length} "
                "sessions the instruments share"
            )
            await fail_analysis(database, analysis_id, reason)
            log.warning("tda analysis has no windows", analysis_id=str(analysis_id))
            return {"status": "failed", "reason": reason}
        try:
            await _analyse(database, analysis_id, row.step, windows, report)
        except StoredWindowsChanged as changed:
            await fail_analysis(database, analysis_id, str(changed))
            log.warning("tda analysis input changed", analysis_id=str(analysis_id))
            return {"status": "failed", "reason": str(changed)}
        except Exception as error:
            if job.attempt >= max_attempts:
                reason = f"failed after {max_attempts} attempts: {type(error).__name__}: {error}"
                await fail_analysis(database, analysis_id, reason)
            raise
        log.info(
            "tda analysis succeeded",
            analysis_id=str(analysis_id),
            windows=len(windows),
            seconds=round(time.perf_counter() - began, 3),
        )
        return {"status": "succeeded", "windows": len(windows)}

    return handle


def _detail(error: BaseException) -> str:
    if isinstance(error, ServiceError):
        return error.detail or error.title
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


async def _analyse(
    database: Database,
    analysis_id: uuid.UUID,
    step: int,
    windows: list[CorrelationWindow],
    report: ProgressReporter,
) -> None:
    total = len(windows)
    async with database.transaction() as session:
        await session.execute(
            update(tda_analysis)
            .where(tda_analysis.c.id == analysis_id)
            .values(
                windows_total=total,
                symbols=list(windows[0].symbols) if windows else None,
            )
        )
        stored = (
            await session.execute(
                select(
                    tda_window.c.seq,
                    tda_window.c.id,
                    tda_window.c.start_date,
                    tda_window.c.end_date,
                    tda_window.c.source_fingerprint,
                    tda_window.c.skipped_reason,
                    persistence_landscape.c.l1,
                    persistence_landscape.c.levels,
                )
                .select_from(
                    tda_window.outerjoin(
                        persistence_landscape,
                        persistence_landscape.c.window_id == tda_window.c.id,
                    )
                )
                .where(tda_window.c.analysis_id == analysis_id)
                .order_by(tda_window.c.seq)
            )
        ).all()
        done = len(stored)
        if [row.seq for row in stored] != list(range(done)):
            raise RuntimeError(f"analysis {analysis_id} has stored windows out of sequence")
        # Raised inside the transaction, so the new total above is not kept either
        _check_unchanged(stored, windows)

    # Resume: the windows already stored, with the L1 norms the later scores need and the
    # landscapes the later transitions need, read back
    history = _History()
    for row in stored:
        history.l1.append(row.l1)
        history.skipped.append(row.skipped_reason)
        levels = None if row.levels is None else np.asarray(row.levels, dtype=np.float64)
        history.transition(row.id, levels)

    for seq in range(done, total):
        await _store_window(database, analysis_id, seq, windows[seq], step, history)
        done = seq + 1
        await report(done / total)

    async with database.transaction() as session:
        counts = (
            await session.execute(
                select(
                    func.count().label("windows"),
                    func.count(tda_window.c.skipped_reason).label("skipped"),
                ).where(tda_window.c.analysis_id == analysis_id)
            )
        ).one()
        flagged = (
            await session.execute(
                select(func.count())
                .select_from(
                    regime_transition.join(
                        tda_window, tda_window.c.id == regime_transition.c.window_id
                    )
                )
                .where(tda_window.c.analysis_id == analysis_id, regime_transition.c.flagged)
            )
        ).scalar_one()
        last_score = (
            await session.execute(
                select(topological_risk_score.c.score)
                .where(topological_risk_score.c.analysis_id == analysis_id)
                .order_by(topological_risk_score.c.window_end.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        finished = (
            await session.execute(
                update(tda_analysis)
                .where(tda_analysis.c.id == analysis_id)
                .values(status="succeeded", finished_at=func.now())
                .returning(tda_analysis.c.qs_quant_version, tda_analysis.c.tda_code_version)
            )
        ).one()
        await add_event(
            session,
            EventEnvelope(
                event_type=COMPLETED,
                producer="risk",
                aggregate_type="tda_analysis",
                aggregate_id=str(analysis_id),
                data={
                    "analysis_id": str(analysis_id),
                    "windows": counts.windows,
                    "skipped": counts.skipped,
                    "flagged": flagged,
                    "last_score": last_score,
                    "qs_quant_version": finished.qs_quant_version,
                    "tda_code_version": finished.tda_code_version,
                },
            ),
        )


def _check_unchanged(stored: Sequence[Any], windows: list[CorrelationWindow]) -> None:
    """Every stored window must be the fetched window of the same position: same dates and the
    same C4 fingerprint (ADR 07 D9). Otherwise :class:`StoredWindowsChanged`."""
    for row in stored:
        fetched = windows[row.seq] if row.seq < len(windows) else None
        if fetched is None or (row.start_date, row.end_date, row.source_fingerprint) != (
            fetched.start,
            fetched.end,
            fetched.fingerprint,
        ):
            raise StoredWindowsChanged(
                f"the market's correlations changed after {len(stored)} windows were stored "
                f"(window {row.seq} differs); start a new analysis"
            )


async def _store_window(
    database: Database,
    analysis_id: uuid.UUID,
    seq: int,
    window: CorrelationWindow,
    step: int,
    history: _History,
) -> None:
    """Every stage of one window, written in one transaction."""
    clean = clean_window(window.cells(), list(window.symbols), dict(window.reasons))
    window_id = uuid.uuid4()
    window_row = {
        "id": window_id,
        "analysis_id": analysis_id,
        "seq": seq,
        "start_date": window.start,
        "end_date": window.end,
        "n_obs": window.n_obs,
        "source_fingerprint": window.fingerprint,
        "symbols": list(clean.symbols),
        "dropped": [{"symbol": d.symbol, "reason": d.reason} for d in clean.dropped],
        "skipped_reason": clean.skipped_reason,
    }

    artifacts: list[tuple[Any, list[dict[str, Any]]]] = []
    l1: float | None = None
    levels: NDArray[np.float64] | None = None
    if clean.skipped_reason is None:
        distance = correlation_distance(clean.rho)
        diagrams = rips_diagrams(distance)
        levels = landscapes(diagrams.h1, GRID)
        l1, l2 = norms(levels, GRID)
        upper = np.triu_indices(distance.shape[0], k=1)
        artifacts = [
            (distance_matrix, [{"window_id": window_id, "condensed": distance[upper].tolist()}]),
            (
                persistence_diagram,
                [
                    {"window_id": window_id, "dim": dim, "idx": idx, "birth": b, "death": d}
                    for dim, pairs in ((0, diagrams.h0), (1, diagrams.h1))
                    for idx, (b, d) in enumerate(pairs.tolist())
                ],
            ),
            (
                betti_sequence,
                [
                    {
                        "window_id": window_id,
                        "dim": 0,
                        "counts": betti_curve(diagrams.h0, GRID, essential=1).tolist(),
                    },
                    {
                        "window_id": window_id,
                        "dim": 1,
                        "counts": betti_curve(diagrams.h1, GRID).tolist(),
                    },
                ],
            ),
            (
                persistence_landscape,
                [{"window_id": window_id, "levels": levels.tolist(), "l1": l1, "l2": l2}],
            ),
        ]
    score = history.score(l1, clean.skipped_reason, step)
    transition = history.transition(window_id, levels)

    async with database.transaction() as session:
        await session.execute(insert(tda_window).values(window_row))
        for table, rows in artifacts:
            if rows:
                await session.execute(insert(table), rows)
        await session.execute(
            insert(topological_risk_score).values(
                window_id=window_id,
                window_end=window.end,
                analysis_id=analysis_id,
                score=score.value,
                reason=score.reason,
            )
        )
        if transition is not None:
            previous_id, found = transition
            await session.execute(
                insert(regime_transition).values(
                    window_id=window_id,
                    previous_window_id=previous_id,
                    landscape_distance=found.distance,
                    threshold=found.threshold,
                    flagged=found.flagged,
                )
            )
            if found.flagged:
                await add_event(
                    session,
                    EventEnvelope(
                        event_type=REGIME,
                        producer="risk",
                        aggregate_type="tda_analysis",
                        aggregate_id=str(analysis_id),
                        data={
                            "analysis_id": str(analysis_id),
                            "window_id": str(window_id),
                            "window_end": window.end.isoformat(),
                            "landscape_distance": found.distance,
                            "threshold": found.threshold,
                        },
                    ),
                )
        await session.execute(
            update(tda_analysis)
            .where(tda_analysis.c.id == analysis_id)
            .values(windows_done=seq + 1)
        )


__all__ = [
    "COMPLETED",
    "KIND",
    "REGIME",
    "TDA_CODE_VERSION",
    "StoredWindowsChanged",
    "make_handler",
    "qs_quant_version",
]
