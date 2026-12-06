"""Ensemble backtest routes, under ``/api/trading`` (task A20, plan item I2-48).

Quants and admins (``create_portfolios``):  POST /portfolios/{id}/ensembles
Signed-in users (any role):  GET /portfolios/{id}/ensembles,
                             GET /portfolios/{id}/ensembles/{ensemble_id}?bins=

A POST ``{"paths": K}`` (1 to 100) creates an ensemble of the portfolio's spec over paths
``0 .. K-1`` of its simulation run, queues its ``engine.ensemble`` job and answers 202.
The outcome is fixed by the spec and the run, so asking again for the same K returns the
same ensemble (``created: false``); an ``Idempotency-Key`` makes a separate one. A
portfolio on a historical replay has no paths: 409 ``urn:quantsim:problem:not-a-simulation``.

The detail serves every stored path outcome and the histogram of their total returns in
``bins`` equal-width bins (default 20, at most 50); the statistics fill in once every
path has run (see :mod:`qs_trading.ensemble`).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status

from qs_template import ServiceError
from qs_template.auth import Authenticator, Capability, Principal
from qs_trading.api_portfolios import PORTFOLIO_NOT_FOUND
from qs_trading.api_store import StoreDependency, TradingStore, ensemble_out
from qs_trading.ensemble import DEFAULT_BINS, NotASimulation
from qs_trading.schemas import (
    EnsembleAccepted,
    EnsembleCreate,
    EnsembleOut,
    EnsembleSummaryOut,
    not_a_simulation,
    not_found,
)

ENSEMBLE_NOT_FOUND: ServiceError = not_found("Ensemble")

MAX_BINS = 50


def build_ensemble_routers(*, auth: Authenticator, store: StoreDependency) -> list[APIRouter]:
    router = APIRouter(prefix="/portfolios/{portfolio_id}/ensembles", tags=["ensembles"])

    Reader = Annotated[Principal, Depends(auth.principal)]
    Runner = Annotated[Principal, Depends(auth.require_capability(Capability.CREATE_PORTFOLIOS))]
    Store = Annotated[TradingStore, Depends(store)]
    IdempotencyKey = Annotated[
        str | None,
        Header(
            alias="Idempotency-Key",
            min_length=1,
            max_length=200,
            description="A new key makes a new ensemble; the same key returns the same one",
        ),
    ]

    async def known(store: TradingStore, portfolio_id: uuid.UUID) -> None:
        if await store.get_portfolio(portfolio_id) is None:
            raise PORTFOLIO_NOT_FOUND

    @router.post(
        "",
        status_code=status.HTTP_202_ACCEPTED,
        responses={401: {}, 403: {}, 404: {}, 409: {}, 422: {}},
    )
    async def start_ensemble(
        portfolio_id: uuid.UUID,
        body: EnsembleCreate,
        principal: Runner,
        store: Store,
        request: Request,
        response: Response,
        idempotency_key: IdempotencyKey = None,
    ) -> EnsembleAccepted:
        await known(store, portfolio_id)
        try:
            accepted = await store.submit_ensemble(
                portfolio_id,
                body.paths,
                owner_id=principal.user_id,
                idempotency_key=idempotency_key,
            )
        except NotASimulation:
            raise not_a_simulation() from None
        response.headers["Location"] = request.url_for(
            "get_ensemble", portfolio_id=str(portfolio_id), ensemble_id=str(accepted.ensemble_id)
        ).path
        return accepted

    @router.get("", responses={401: {}, 404: {}})
    async def list_ensembles(
        portfolio_id: uuid.UUID, _: Reader, store: Store
    ) -> list[EnsembleSummaryOut]:
        await known(store, portfolio_id)
        return await store.list_ensembles(portfolio_id)

    @router.get("/{ensemble_id}", responses={401: {}, 404: {}, 422: {}})
    async def get_ensemble(
        portfolio_id: uuid.UUID,
        ensemble_id: uuid.UUID,
        _: Reader,
        store: Store,
        bins: Annotated[int, Query(ge=1, le=MAX_BINS)] = DEFAULT_BINS,
    ) -> EnsembleOut:
        found = await store.get_ensemble(portfolio_id, ensemble_id)
        if found is None:
            raise ENSEMBLE_NOT_FOUND
        summary, outcomes = found
        return ensemble_out(summary, outcomes, bins)

    return [router]
