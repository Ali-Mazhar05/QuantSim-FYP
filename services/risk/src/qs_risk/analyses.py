"""The TDA analysis record: failing it, and the read side's correction of a stale status.

An analysis is ``queued``, ``running``, ``succeeded`` or ``failed``. Its job (K1) normally moves it
on. If a worker dies on its last attempt, K1 fails the job without the handler running, and the
analysis would stay ``queued`` or ``running`` for ever: :func:`reconcile`, called by the reads,
reports and stores it as failed with the job's error (ADR 07 D10).
"""

import uuid
from collections.abc import Mapping
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from qs_risk.models import job, tda_analysis
from qs_template import Database

UNFINISHED = ("queued", "running")
JOB_FAILED = "the analysis job failed"


async def fail_analysis(database: Database, analysis_id: uuid.UUID, reason: str) -> None:
    """Marks the analysis failed with ``reason``, in its own transaction."""
    async with database.transaction() as session:
        await session.execute(
            update(tda_analysis)
            .where(tda_analysis.c.id == analysis_id)
            .values(status="failed", failure_reason=reason, finished_at=func.now())
        )


async def reconcile(session: AsyncSession, analysis: Mapping[Any, Any]) -> dict[str, Any]:
    """The analysis as it really stands. An unfinished analysis whose job K1 has failed is failed,
    with the job's error as its reason; the row is corrected in the caller's transaction."""
    current = dict(analysis)
    if current["status"] not in UNFINISHED or current.get("job_id") is None:
        return current
    state = (
        await session.execute(
            select(job.c.status, job.c.error).where(job.c.id == current["job_id"])
        )
    ).first()
    if state is None or state.status != "failed":
        return current
    reason = state.error or JOB_FAILED
    changed = (
        await session.execute(
            update(tda_analysis)
            .where(tda_analysis.c.id == current["id"], tda_analysis.c.status.in_(UNFINISHED))
            .values(status="failed", failure_reason=reason, finished_at=func.now())
            .returning(*tda_analysis.c)
        )
    ).first()
    return dict(changed._mapping) if changed is not None else current
