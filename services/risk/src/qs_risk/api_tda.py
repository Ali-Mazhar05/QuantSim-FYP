"""TDA analysis routes, under ``/api/risk/tda`` (ADR 07).

Analysts, quants and admins (``run_tda``):  POST /analyses
Signed-in users (any role):  GET /analyses, /analyses/{id}, /analyses/{id}/windows,
    /analyses/{id}/windows/{window_id}/{distance,diagram,betti,landscape},
    /analyses/{id}/windows/{window_id}/complex?scale=<epsilon in [0, 2]>,
    /analyses/{id}/scores, /analyses/{id}/transitions,
    /analyses/{id}/signal?scale=<epsilon in [0, 2], optional>

A POST queues the ``tda.analysis`` job and answers 202 with the analysis id and the job id; the
worker does the work. The ``Idempotency-Key`` header is required: the same key from the same user
returns the first answer, so a retried submit never starts a second analysis.

The reads return stored rows only, except three that compute at a scale ε: ``complex``, the
complex from the window's stored distance matrix (C-FR-23); ``landscape?scale=``, the landscape
of the stored diagram cut at ε; and ``signal``, every window's scores and flag at ε from the
stored diagrams cut at ε, at the analysis's default ε when none is given (ADR 07 D11, C-FR-24).
An unknown analysis or window is a 404 (``urn:quantsim:problem:not-found``); an artifact of a
skipped window is a 409 (``urn:quantsim:problem:analysis-not-ready``). The lists are paged by
an opaque ``cursor``.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from qs_risk.domain.tda import MIN_ASSETS, TDA_CODE_VERSION
from qs_risk.domain.tda.filtration import SCALE_MAX
from qs_risk.jobs import job_queue
from qs_risk.models import MAX_BASKET, tda_analysis
from qs_risk.ports import CorrelationSource
from qs_risk.reads import (
    get_analysis,
    get_betti,
    get_complex,
    get_diagram,
    get_distance,
    get_landscape,
    get_signal,
    list_analyses,
    list_scores,
    list_transitions,
    list_windows,
)
from qs_risk.schemas import (
    AnalysisOut,
    AnalysisPage,
    BettiOut,
    ComplexOut,
    DiagramOut,
    DistanceOut,
    LandscapeOut,
    ScoreOut,
    SignalOut,
    TransitionOut,
    WindowPage,
)
from qs_risk.settings import RiskSettings
from qs_risk.tda_job import KIND, qs_quant_version
from qs_template import Database, ServiceError
from qs_template.auth import Authenticator, Capability, Principal

INVALID = "urn:quantsim:problem:invalid-tda-request"
UNAVAILABLE = "urn:quantsim:problem:tda-unavailable"
MIN_WINDOW_LENGTH = 20
ANALYSIS_PAGE, MAX_ANALYSIS_PAGE = 50, 200
WINDOW_PAGE, MAX_WINDOW_PAGE = 100, 1000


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
    Reader = Annotated[Principal, Depends(auth.principal)]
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

    Cursor = Annotated[str | None, Query(description="next_cursor of the previous page")]
    read_errors: dict[int | str, dict[str, Any]] = {401: {}, 404: {}}
    artifact_errors: dict[int | str, dict[str, Any]] = {401: {}, 404: {}, 409: {}}
    complex_errors: dict[int | str, dict[str, Any]] = {401: {}, 404: {}, 409: {}, 422: {}}

    @router.get("/analyses", responses={401: {}, 422: {}})
    async def analyses(
        _: Reader,
        session: Session,
        cursor: Cursor = None,
        limit: Annotated[int, Query(ge=1, le=MAX_ANALYSIS_PAGE)] = ANALYSIS_PAGE,
    ) -> AnalysisPage:
        return await list_analyses(session, cursor, limit)

    @router.get("/analyses/{analysis_id}", responses=read_errors)
    async def analysis(analysis_id: uuid.UUID, _: Reader, session: Session) -> AnalysisOut:
        return await get_analysis(session, analysis_id)

    @router.get("/analyses/{analysis_id}/windows", responses={401: {}, 404: {}, 422: {}})
    async def windows(
        analysis_id: uuid.UUID,
        _: Reader,
        session: Session,
        cursor: Cursor = None,
        limit: Annotated[int, Query(ge=1, le=MAX_WINDOW_PAGE)] = WINDOW_PAGE,
    ) -> WindowPage:
        return await list_windows(session, analysis_id, cursor, limit)

    @router.get("/analyses/{analysis_id}/windows/{window_id}/distance", responses=artifact_errors)
    async def distance(
        analysis_id: uuid.UUID, window_id: uuid.UUID, _: Reader, session: Session
    ) -> DistanceOut:
        return await get_distance(session, analysis_id, window_id)

    @router.get("/analyses/{analysis_id}/windows/{window_id}/diagram", responses=artifact_errors)
    async def diagram(
        analysis_id: uuid.UUID, window_id: uuid.UUID, _: Reader, session: Session
    ) -> DiagramOut:
        return await get_diagram(session, analysis_id, window_id)

    @router.get("/analyses/{analysis_id}/windows/{window_id}/betti", responses=artifact_errors)
    async def betti(
        analysis_id: uuid.UUID, window_id: uuid.UUID, _: Reader, session: Session
    ) -> BettiOut:
        return await get_betti(session, analysis_id, window_id)

    @router.get("/analyses/{analysis_id}/windows/{window_id}/landscape", responses=complex_errors)
    async def landscape(
        analysis_id: uuid.UUID,
        window_id: uuid.UUID,
        _: Reader,
        session: Session,
        scale: Annotated[
            float | None,
            Query(ge=0.0, le=SCALE_MAX, description="Cut the diagram at this ε; stored if absent"),
        ] = None,
    ) -> LandscapeOut:
        """The stored landscape, or the landscape of the diagram cut at ``scale`` (D11)."""
        return await get_landscape(session, analysis_id, window_id, scale)

    @router.get("/analyses/{analysis_id}/windows/{window_id}/complex", responses=complex_errors)
    async def complex_at_scale(
        analysis_id: uuid.UUID,
        window_id: uuid.UUID,
        _: Reader,
        session: Session,
        scale: Annotated[float, Query(ge=0.0, le=SCALE_MAX, description="Filtration scale")],
    ) -> ComplexOut:
        """The window's complex at ``scale``: its edges, filled triangles, components, and the
        loops (H1) alive there, each with one cycle of assets (C-FR-23)."""
        return await get_complex(session, analysis_id, window_id, scale)

    @router.get("/analyses/{analysis_id}/scores", responses=read_errors)
    async def scores(analysis_id: uuid.UUID, _: Reader, session: Session) -> list[ScoreOut]:
        return await list_scores(session, analysis_id)

    @router.get("/analyses/{analysis_id}/signal", responses={**read_errors, 422: {}})
    async def signal(
        analysis_id: uuid.UUID,
        _: Reader,
        session: Session,
        scale: Annotated[
            float | None,
            Query(ge=0.0, le=SCALE_MAX, description="Filtration scale ε; the default if absent"),
        ] = None,
    ) -> SignalOut:
        """Every window's complexity, transition and regime-shift score at ``scale``, from the
        stored H1 diagrams cut at ε (ADR 07 D11, C-FR-24)."""
        return await get_signal(session, analysis_id, scale)

    @router.get("/analyses/{analysis_id}/transitions", responses=read_errors)
    async def transitions(
        analysis_id: uuid.UUID, _: Reader, session: Session
    ) -> list[TransitionOut]:
        return await list_transitions(session, analysis_id)

    return [router]
