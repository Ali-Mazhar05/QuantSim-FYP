"""TDA analysis routes, under ``/api/risk/tda`` (ADR 07).

Analysts, quants and admins (``run_tda``):  POST /analyses

A POST queues the ``tda.analysis`` job and answers 202 with the analysis id and the job id; the
worker does the work. The ``Idempotency-Key`` header is required: the same key from the same user
returns the first answer, so a retried submit never starts a second analysis.
"""

import uuid
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Header, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from qs_risk.domain.tda import MIN_ASSETS, TDA_CODE_VERSION
from qs_risk.jobs import job_queue
from qs_risk.models import MAX_BASKET, tda_analysis
from qs_risk.ports import CorrelationSource
from qs_risk.settings import RiskSettings
from qs_risk.tda_job import KIND, qs_quant_version
from qs_template import Database, ServiceError
from qs_template.auth import Authenticator, Capability, Principal

INVALID = "urn:quantsim:problem:invalid-tda-request"
UNAVAILABLE = "urn:quantsim:problem:tda-unavailable"
MIN_WINDOW_LENGTH = 20


class AnalysisCreate(BaseModel):
    """A TDA analysis of one basket over a date range."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "instrument_ids": ["8f1d3c2e-0000-4000-8000-000000000001"] * 8,
                "start": "2015-01-02",
                "end": "2026-06-30",
                "window_length": 60,
                "step": 5,
            }
        },
    )

    instrument_ids: list[uuid.UUID] = Field(
        description=f"The basket: {MIN_ASSETS} to {MAX_BASKET} distinct instruments"
    )
    start: date = Field(description="First session of the range, inclusive")
    end: date = Field(description="Last session of the range, inclusive; after start")
    window_length: int = Field(default=60, description="Sessions per window, at least 20")
    step: int = Field(default=5, description="Sessions between window starts, at least 1")


class AnalysisAccepted(BaseModel):
    """The queued analysis and its job."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "id": "3b0c8f9e-5d6a-4c1b-9f3e-2a7d4e6b8c10",
                "job_id": "9a2e4c6b-1f3d-4e5a-8b7c-0d9e1f2a3b4c",
            }
        }
    )

    id: uuid.UUID = Field(description="The analysis id, to read its progress and results")
    job_id: uuid.UUID = Field(description="The job that runs the analysis")


def invalid(detail: str) -> ServiceError:
    return ServiceError(422, "Invalid TDA request", detail, type_=INVALID)


def check(body: AnalysisCreate) -> None:
    """The rules of an analysis request; each refusal names its rule."""
    size = len(body.instrument_ids)
    if size < MIN_ASSETS:
        raise invalid(f"The basket has {size} instruments; at least {MIN_ASSETS} are needed.")
    if size > MAX_BASKET:
        raise invalid(f"The basket has {size} instruments; at most {MAX_BASKET} are allowed.")
    if len(set(body.instrument_ids)) != size:
        raise invalid("Each instrument may appear once in the basket.")
    if body.start >= body.end:
        raise invalid("start must be before end.")
    if body.window_length < MIN_WINDOW_LENGTH:
        raise invalid(f"window_length must be at least {MIN_WINDOW_LENGTH} sessions.")
    if body.step < 1:
        raise invalid("step must be at least 1 session.")


def build_tda_routers(
    *,
    auth: Authenticator,
    database: Database,
    settings: RiskSettings,
    source: CorrelationSource | None,
) -> list[APIRouter]:
    router = APIRouter(prefix="/tda", tags=["tda"])
    Runner = Annotated[Principal, Depends(auth.require_capability(Capability.RUN_TDA))]
    Session = Annotated[AsyncSession, Depends(database.session, scope="function")]
    IdempotencyKey = Annotated[
        str,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=200,
            description="Required. The same key from the same user returns the first answer",
        ),
    ]
    queue = job_queue(settings)

    @router.post(
        "/analyses",
        status_code=status.HTTP_202_ACCEPTED,
        responses={401: {}, 403: {}, 422: {}, 503: {}},
    )
    async def start_analysis(
        body: AnalysisCreate,
        actor: Runner,
        session: Session,
        idempotency_key: IdempotencyKey,
    ) -> AnalysisAccepted:
        if source is None:
            raise ServiceError(
                503,
                "TDA analysis is not available",
                "No correlation source is configured for this deployment.",
                type_=UNAVAILABLE,
            )
        check(body)
        new_id = (
            await session.execute(
                pg_insert(tda_analysis)
                .values(
                    id=uuid.uuid4(),
                    owner_id=actor.user_id,
                    status="queued",
                    instrument_ids=body.instrument_ids,
                    start_date=body.start,
                    end_date=body.end,
                    window_length=body.window_length,
                    step=body.step,
                    qs_quant_version=qs_quant_version(),
                    tda_code_version=TDA_CODE_VERSION,
                    idempotency_key=idempotency_key,
                )
                .on_conflict_do_nothing(constraint="tda_analysis_idempotency")
                .returning(tda_analysis.c.id)
            )
        ).scalar_one_or_none()
        if new_id is None:  # this user already sent this key: the first answer
            first = (
                await session.execute(
                    select(tda_analysis.c.id, tda_analysis.c.job_id).where(
                        tda_analysis.c.owner_id == actor.user_id,
                        tda_analysis.c.idempotency_key == idempotency_key,
                    )
                )
            ).one()
            return AnalysisAccepted(id=first.id, job_id=first.job_id)
        submitted = await queue.submit(
            session,
            KIND,
            {"analysis_id": str(new_id)},
            idempotency_key=f"tda:{actor.user_id}:{idempotency_key}",
        )
        await session.execute(
            update(tda_analysis).where(tda_analysis.c.id == new_id).values(job_id=submitted.id)
        )
        return AnalysisAccepted(id=new_id, job_id=submitted.id)

    return [router]
