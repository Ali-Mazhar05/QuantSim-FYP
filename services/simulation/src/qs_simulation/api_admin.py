"""Queue depth and job duration for the operator (B-NFR-13, DL-024, DL-047):
``GET /api/simulation/admin/queue``.

Administrators (``configure_system``) read how many jobs of each kind wait, run, finished and
failed, how long the oldest waiting job has waited, how many leases have expired (a worker that
died holding a job) and how long the jobs that finished in the last 24 hours took (count, p50, p95,
max of ``finished_at - started_at``, the last attempt). It reads the job table and writes nothing,
so it can be polled by a person or by a metrics scraper that wants a number.
"""

from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import Float, and_, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.expression import ColumnElement

from qs_simulation.models import job
from qs_template import Database
from qs_template.auth import Authenticator, Capability, Principal

DURATION_WINDOW = timedelta(hours=24)
_HOURS = DURATION_WINDOW.total_seconds() / 3600


class Durations(BaseModel):
    window_hours: float = Field(description="Jobs that finished within this many hours are timed")
    count: int = Field(description="Finished (succeeded or failed) jobs in the window")
    p50_seconds: float | None = Field(description="Median duration; null when none finished")
    p95_seconds: float | None
    max_seconds: float | None


class KindDepth(BaseModel):
    kind: str
    queued: int
    running: int
    succeeded: int
    failed: int
    oldest_queued_seconds: float | None = Field(
        description="How long the longest waiting job has waited; null when none waits"
    )
    expired_leases: int = Field(description="Running jobs whose worker's lease has run out")
    durations: Durations = Field(description="How long this kind's recent jobs took")


class QueueDepth(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "queued": 2,
                    "running": 1,
                    "kinds": [
                        {
                            "kind": "monte_carlo",
                            "queued": 2,
                            "running": 1,
                            "succeeded": 14,
                            "failed": 0,
                            "oldest_queued_seconds": 12.4,
                            "expired_leases": 0,
                            "durations": {
                                "window_hours": 24.0,
                                "count": 14,
                                "p50_seconds": 3.2,
                                "p95_seconds": 9.8,
                                "max_seconds": 11.0,
                            },
                        }
                    ],
                }
            ]
        }
    )

    queued: int
    running: int
    kinds: list[KindDepth]


def build_admin_routers(*, auth: Authenticator, database: Database) -> list[APIRouter]:
    router = APIRouter(prefix="/admin", tags=["admin"])
    Admin = Annotated[Principal, Depends(auth.require_capability(Capability.CONFIGURE_SYSTEM))]
    Session = Annotated[AsyncSession, Depends(database.session, scope="function")]

    @router.get("/queue", response_model=QueueDepth, responses={401: {}, 403: {}})
    async def queue_depth(_: Admin, session: Session) -> QueueDepth:
        now = func.now()

        rows = (
            await session.execute(
                select(
                    job.c.kind,
                    _in("queued").label("queued"),
                    _in("running").label("running"),
                    _in("succeeded").label("succeeded"),
                    _in("failed").label("failed"),
                    func.extract(
                        "epoch", now - func.min(case((job.c.status == "queued", job.c.created_at)))
                    ).label("oldest"),
                    func.count()
                    .filter(and_(job.c.status == "running", job.c.lease_expires_at < now))
                    .label("expired"),
                )
                .group_by(job.c.kind)
                .order_by(job.c.kind)
            )
        ).all()
        timed = await _durations(session)
        kinds = [
            KindDepth(
                kind=r.kind,
                queued=r.queued,
                running=r.running,
                succeeded=r.succeeded,
                failed=r.failed,
                oldest_queued_seconds=None if r.oldest is None else round(float(r.oldest), 3),
                expired_leases=r.expired,
                durations=timed.get(r.kind, _no_durations()),
            )
            for r in rows
        ]
        return QueueDepth(
            queued=sum(k.queued for k in kinds), running=sum(k.running for k in kinds), kinds=kinds
        )

    return [router]


async def _durations(session: AsyncSession) -> dict[str, Durations]:
    """Per kind, the durations of the jobs that finished within ``DURATION_WINDOW``."""
    seconds = cast(func.extract("epoch", job.c.finished_at - job.c.started_at), Float)
    rows = (
        await session.execute(
            select(
                job.c.kind,
                func.count().label("n"),
                func.percentile_cont(0.5).within_group(seconds).label("p50"),
                func.percentile_cont(0.95).within_group(seconds).label("p95"),
                func.max(seconds).label("longest"),
            )
            .where(
                job.c.status.in_(("succeeded", "failed")),
                job.c.started_at.is_not(None),
                job.c.finished_at.is_not(None),
                job.c.finished_at >= func.now() - DURATION_WINDOW,
            )
            .group_by(job.c.kind)
        )
    ).all()
    return {
        r.kind: Durations(
            window_hours=_HOURS,
            count=r.n,
            p50_seconds=_round(r.p50),
            p95_seconds=_round(r.p95),
            max_seconds=_round(r.longest),
        )
        for r in rows
    }


def _no_durations() -> Durations:
    return Durations(
        window_hours=_HOURS, count=0, p50_seconds=None, p95_seconds=None, max_seconds=None
    )


def _round(value: Any) -> float | None:
    return None if value is None else round(float(value), 3)


def _in(status: str) -> ColumnElement[int]:
    """How many jobs are in ``status`` (a FILTER over the group)."""
    return func.count().filter(job.c.status == status)
