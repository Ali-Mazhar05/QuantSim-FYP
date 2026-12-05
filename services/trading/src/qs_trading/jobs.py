"""Background job handlers of the Trading service, by job kind.

A handler receives the claimed job and a progress reporter and returns a JSON-able result
(or ``None``). :func:`build_handlers` gives the handlers the worker runs; the API submits
jobs of the same kinds through :func:`job_queue`.

``engine.run`` (task A14) runs one portfolio over its market environment: payload
``{"portfolio_id": "<uuid>"}``, progress = sessions committed / sessions in the
environment, reported (and the lease extended) after every session. A retried or
reclaimed job resumes from the committed log (A-FR-13). The result is the run's final
``seq``, hash and value.

A run may be **paced** (task A20, I2-49): ``{"portfolio_id", "replay_session_id"}``
makes it follow a replay session of the market service through a
:class:`~qs_trading.pacing.Pacer` (see :mod:`qs_trading.pacing`); the clock is read over
the market feed's client (:func:`session_clocks`).

``engine.ensemble`` (task A20, I2-48) runs a portfolio's spec over the first K paths of
its simulation run: payload ``{"ensemble_id": "<uuid>"}``, progress = paths stored / K.
Each path is stored as it finishes, so a retried job runs only the paths still missing
(:mod:`qs_trading.ensemble_store`); the result is the ensemble's distribution hash.

Which market environments a run can open comes from :func:`environment_factory`: a
replay over the market service's feed when ``QS_TRADING_MARKET_URL`` is set, a simulation
path over the simulation service's feed when ``QS_TRADING_SIMULATION_URL`` is set (the
HTTP adapters, A17); otherwise, on LOCAL and DEV with ``QS_TRADING_DEMO_ENVIRONMENTS`` set,
the fixture files of a directory, or none.

**Permanent and transient failures.** The K1 worker queues a job whose handler raised
again while attempts remain. That suits a lost database connection or a timeout, but a
run that failed because of what it runs on fails the same way every time, so the handler
records those failures as final itself, with K1's own ``JobQueue.fail(..., retry=False)``:
:data:`PERMANENT_ERRORS` lists them (no portfolio, the engine refusing the spec or the
ticks, a resume that does not reproduce the log, a source fingerprint that changed, a
fixture that is missing or invalid, no market adapter, a log that does not fold, a feed
that refuses the environment or breaks the contract). The
fail is fenced by the claim: it only applies while the job is still ``running`` on the
attempt this handler was given, under the lease owner that holds it, so a worker that
already lost the job cannot end it. The handler then returns, and the worker's own
``complete`` finds the job no longer running and leaves it failed.

Everything else is transient and retried up to ``max_attempts``: database and connection
errors, timeouts, a feed that is down for now
(:class:`~qs_trading.adapters.feed_client.FeedUnavailable`: K3's ``upstream-down`` once its
own retries are spent, its ``circuit-open``, or the provider's 429 or 5xx other than 501),
and
:class:`~qs_trading.engine.store.ChainConflict`. A chain conflict means another writer
appended to the log first (a reclaimed job whose old worker was still running); a retry
resumes from the committed log (A-FR-13) and either continues or finds the run complete,
so retrying it is both safe and the way it heals.
"""

import time
import uuid
from collections.abc import Callable
from pathlib import Path

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from structlog.contextvars import bound_contextvars

from qs_template import Database
from qs_template.jobs import Handler, Job, JobQueue, ProgressReporter, Submitted
from qs_template.logging import get_logger
from qs_template.service_client import TokenProvider, service_tokens_from_settings
from qs_template.tracing import job_payload_context
from qs_trading.adapters.feed_client import FeedClient, service_client_feed
from qs_trading.adapters.file_environment import FixtureError, file_environments
from qs_trading.adapters.http_environment import (
    PermanentFeedError,
    ReplayFeed,
    SimulationPathFeed,
)
from qs_trading.adapters.http_session_clock import HttpSessionClock
from qs_trading.domain.accounting import AccountingError
from qs_trading.domain.strategies import UnknownStrategyKind
from qs_trading.domain.strategy import LookAheadError
from qs_trading.engine.core import EngineError, RunSpec
from qs_trading.engine.runner import RunResult, run_portfolio
from qs_trading.engine.store import PortfolioNotFound, PortfolioStore, load_spec
from qs_trading.ensemble import NotASimulation, path_spec, run_path, summarise
from qs_trading.ensemble_store import (
    EnsembleNotFound,
    complete_ensemble,
    load_ensemble,
    store_path,
    stored_paths,
)
from qs_trading.models import job
from qs_trading.pacing import (
    PacedSessionMismatch,
    PacedSessionStalled,
    Pacer,
    SessionClock,
)
from qs_trading.ports.market_environment import (
    EnvironmentRef,
    FingerprintChanged,
    MarketEnvironment,
    MarketEnvironmentError,
    MissingAdjustedPrices,
)
from qs_trading.projections.fold import ProjectionError
from qs_trading.settings import TradingSettings

__all__ = [
    "BUNDLED_DEMO_ENVIRONMENTS",
    "ENGINE_ENSEMBLE",
    "ENGINE_RUN",
    "PERMANENT_ERRORS",
    "ClockFactory",
    "EnvironmentFactory",
    "NoMarketAdapter",
    "NoSessionClock",
    "build_handlers",
    "engine_ensemble_handler",
    "engine_ensemble_key",
    "engine_run_handler",
    "engine_run_key",
    "environment_factory",
    "fail_permanently",
    "is_permanent",
    "job_queue",
    "no_clocks",
    "no_environments",
    "service_tokens",
    "session_clocks",
    "submit_engine_ensemble",
    "submit_engine_run",
]

log = get_logger(__name__)

ENGINE_RUN = "engine.run"
ENGINE_ENSEMBLE = "engine.ensemble"

EnvironmentFactory = Callable[[EnvironmentRef], MarketEnvironment]
"""Opens the market environment a portfolio is bound to."""

ClockFactory = Callable[[str], SessionClock]
"""Opens the clock of a replay session, by its id (paced runs)."""


class NoMarketAdapter(MarketEnvironmentError):
    """No adapter is configured for the portfolio's kind of environment."""


class NoSessionClock(MarketEnvironmentError):
    """A paced run, but no market service is configured to read the session from."""


def no_clocks(session_id: str) -> SessionClock:
    """The clock factory without a market service: every paced run fails clearly."""
    raise NoSessionClock(
        f"replay session {session_id}: no market service is configured"
        " (QS_TRADING_MARKET_URL) to follow it"
    )


def no_environments(ref: EnvironmentRef) -> MarketEnvironment:
    """The factory until the HTTP adapters (A17) are wired: every run fails clearly."""
    raise NoMarketAdapter(f"no market adapter is configured for {ref.env_type} {ref.env_id}")


PERMANENT_ERRORS: tuple[type[Exception], ...] = (
    PortfolioNotFound,
    EngineError,  # ResumeMismatch included
    FingerprintChanged,
    MissingAdjustedPrices,
    FixtureError,
    NoMarketAdapter,
    PermanentFeedError,  # 401/403/404/409/501, other 4xx, a contract violation
    ProjectionError,
    UnknownStrategyKind,
    ValidationError,
    AccountingError,
    LookAheadError,
    EnsembleNotFound,
    NotASimulation,
    NoSessionClock,
    PacedSessionMismatch,
    PacedSessionStalled,
)
"""Failures of an ``engine.run`` job that a retry cannot fix: they follow from the stored
spec, the portfolio's bound fingerprint or the environment's data, which a retry reads
again unchanged. Deliberately not listed: :class:`MarketEnvironmentError` as a whole (the
HTTP adapters raise ``FeedUnavailable``, one of them, for a feed that is only down for now:
429, 5xx other than 501, timeouts and connection errors), plain ``ValueError`` and
``RuntimeError``, and :class:`~qs_trading.engine.store.ChainConflict`."""


def is_permanent(error: BaseException) -> bool:
    """Whether a failed run should end its job for good rather than be retried."""
    return isinstance(error, PERMANENT_ERRORS)


async def fail_permanently(
    database: Database, queue: JobQueue, claimed: Job, error: BaseException
) -> str | None:
    """Marks ``claimed`` failed with no retry (K1 ``fail(retry=False)``) while the job is
    still running on this claim. Returns the new status, or ``None`` when the claim was
    already lost (the job is then left to its new owner)."""
    t = queue.table
    message = f"{type(error).__name__}: {error}"
    async with database.transaction() as session:
        owner = await session.scalar(
            select(t.c.lease_owner)
            .where(t.c.id == claimed.id, t.c.status == "running", t.c.attempts == claimed.attempt)
            .with_for_update()
        )
        if owner is None:
            return None
        return await queue.fail(session, claimed.id, str(owner), message, retry=False)


BUNDLED_DEMO_ENVIRONMENTS = Path(__file__).resolve().parent / "demo" / "environments"
"""The demo fixtures shipped inside the package (and so inside the image)."""


def _local_factory(settings: TradingSettings) -> EnvironmentFactory:
    """The demo fixtures when ``QS_TRADING_DEMO_ENVIRONMENTS`` is set (``bundled`` = the
    package's own), otherwise none."""
    configured = settings.trading_demo_environments
    if not configured:
        return no_environments
    directory = BUNDLED_DEMO_ENVIRONMENTS if configured == "bundled" else Path(configured)
    if not directory.is_dir():
        raise ValueError(f"QS_TRADING_DEMO_ENVIRONMENTS: {directory} is not a directory")
    return file_environments(directory)


def service_tokens(settings: TradingSettings) -> TokenProvider:
    """The token the worker sends to the feeds (ADR 09): short-lived tokens from the
    Platform service when ``QS_SERVICE_TOKEN_URL`` and ``QS_SERVICE_CLIENT_SECRET`` are set
    (every deployed environment), otherwise the DEV static token ``QS_SERVICE_TOKEN``
    (local and dev only)."""
    return service_tokens_from_settings(settings)


def _feed_client(settings: TradingSettings, base_url: str, tokens: TokenProvider) -> FeedClient:
    return service_client_feed(
        base_url, tokens, timeout_seconds=settings.trading_feed_timeout_seconds
    )


def environment_factory(
    settings: TradingSettings,
    *,
    market: FeedClient | None = None,
    simulation: FeedClient | None = None,
    tokens: TokenProvider | None = None,
) -> EnvironmentFactory:
    """The environments the worker can run over. A replay is read from the market
    service's feed when ``QS_TRADING_MARKET_URL`` is set, a simulation path from the
    simulation service's when ``QS_TRADING_SIMULATION_URL`` is set (one client each,
    shared by every run of the worker; ``market`` and ``simulation`` replace them in
    tests). The feeds are read through K3's ``ServiceClient`` with ``tokens`` (by default
    :func:`service_tokens`). A kind with no URL falls back to the demo fixtures when
    ``QS_TRADING_DEMO_ENVIRONMENTS`` is set, otherwise to none. A configured directory that
    does not exist, or a feed URL without a service token configured, stops the worker from
    starting. A demo environment is always read from its file, feed or not."""
    local = _local_factory(settings)

    def client(base_url: str) -> FeedClient:
        nonlocal tokens
        if tokens is None:
            tokens = service_tokens(settings)
        return _feed_client(settings, base_url, tokens)

    if market is None and settings.trading_market_url:
        market = client(settings.trading_market_url)
    if simulation is None and settings.trading_simulation_url:
        simulation = client(settings.trading_simulation_url)
    if market is None and simulation is None:
        return local
    ttl = settings.trading_fingerprint_cache_seconds
    configured = settings.trading_demo_environments
    demo = (
        None
        if not configured
        else (BUNDLED_DEMO_ENVIRONMENTS if configured == "bundled" else Path(configured))
    )

    def open_environment(ref: EnvironmentRef) -> MarketEnvironment:
        # A bundled demo environment (LOCAL and DEV) is read from its file even when a feed
        # is configured, so DEV can run both the demo and a feed side by side
        if demo is not None and (demo / f"{ref.env_id}.json").is_file():
            return local(ref)
        if ref.env_type == "replay" and market is not None:
            return ReplayFeed(market, ref.env_id, fingerprint_ttl_seconds=ttl)
        if ref.env_type == "simulation" and simulation is not None and ref.path_index is not None:
            return SimulationPathFeed(
                simulation, ref.env_id, ref.path_index, fingerprint_ttl_seconds=ttl
            )
        return local(ref)

    return open_environment


def session_clocks(
    settings: TradingSettings,
    *,
    market: FeedClient | None = None,
    tokens: TokenProvider | None = None,
) -> ClockFactory:
    """Replay-session clocks read from the market service when ``QS_TRADING_MARKET_URL``
    is set (through K3's ``ServiceClient``, as the replay feed is), otherwise none."""
    if market is None:
        if not settings.trading_market_url:
            return no_clocks
        market = _feed_client(
            settings, settings.trading_market_url, tokens or service_tokens(settings)
        )
    client = market

    def open_clock(session_id: str) -> SessionClock:
        return HttpSessionClock(client, session_id)

    return open_clock


def job_queue(settings: TradingSettings) -> JobQueue:
    return JobQueue(
        job, lease_seconds=settings.job_lease_seconds, max_attempts=settings.job_max_attempts
    )


def engine_run_key(portfolio_id: uuid.UUID, idempotency_key: str | None = None) -> str:
    """The job idempotency key of a portfolio's run. Without a client key a portfolio has
    one run job, which is what its single append-only log allows."""
    base = f"{ENGINE_RUN}:{portfolio_id}"
    return base if idempotency_key is None else f"{base}:{idempotency_key}"


async def submit_engine_run(
    session: AsyncSession,
    queue: JobQueue,
    portfolio_id: uuid.UUID,
    *,
    idempotency_key: str | None = None,
    replay_session_id: uuid.UUID | None = None,
) -> Submitted:
    """Queue the run of ``portfolio_id`` (paced by ``replay_session_id`` when given), or
    return the job already queued for it."""
    payload = {"portfolio_id": str(portfolio_id), **job_payload_context()}
    if replay_session_id is not None:
        payload["replay_session_id"] = str(replay_session_id)
    return await queue.submit(
        session,
        ENGINE_RUN,
        payload,
        idempotency_key=engine_run_key(portfolio_id, idempotency_key),
    )


def engine_ensemble_key(
    portfolio_id: uuid.UUID, paths: int, idempotency_key: str | None = None
) -> str:
    """The job idempotency key of an ensemble. Without a client key a portfolio has one
    ensemble per path count: its outcome is fixed by the spec and the run, so asking again
    returns the one already made."""
    base = f"{ENGINE_ENSEMBLE}:{portfolio_id}:{paths}"
    return base if idempotency_key is None else f"{base}:{idempotency_key}"


async def submit_engine_ensemble(
    session: AsyncSession,
    queue: JobQueue,
    ensemble_id: uuid.UUID,
    *,
    idempotency_key: str,
) -> Submitted:
    """Queue the ensemble job of ``ensemble_id`` under ``idempotency_key`` (from
    :func:`engine_ensemble_key`), or return the job that key already has."""
    return await queue.submit(
        session,
        ENGINE_ENSEMBLE,
        {"ensemble_id": str(ensemble_id), **job_payload_context()},
        idempotency_key=idempotency_key,
    )


def engine_ensemble_handler(
    database: Database, environments: EnvironmentFactory, queue: JobQueue | None = None
) -> Handler:
    """The ``engine.ensemble`` handler: every missing path of the ensemble, then its
    summary. Failures are permanent or transient exactly as for ``engine.run``."""
    jobs = queue or JobQueue(job)

    async def handle(claimed: Job, report: ProgressReporter) -> dict[str, object] | None:
        ensemble = str(claimed.payload.get("ensemble_id"))
        with bound_contextvars(job_id=str(claimed.id), ensemble_id=ensemble):
            started, outcome = time.monotonic(), "raised"
            log.info("ensemble started", attempt=claimed.attempt)
            try:
                result = await run_job(claimed, report)
                outcome = "completed" if result is not None else "failed permanently"
                return result
            finally:
                seconds = round(time.monotonic() - started, 3)
                log.info("ensemble ended", outcome=outcome, duration_seconds=seconds)

    async def run_job(claimed: Job, report: ProgressReporter) -> dict[str, object] | None:
        try:
            ensemble_id = uuid.UUID(str(claimed.payload["ensemble_id"]))
            async with database.transaction() as session:
                row = await load_ensemble(session, ensemble_id)
                spec = await load_spec(session, row.portfolio_id)
                done = {o.path_index for o in await stored_paths(session, ensemble_id)}
            for index in range(row.paths):
                if index not in done:
                    moved = path_spec(spec, index)
                    outcome = await run_path(moved, environments(moved.environment))
                    async with database.transaction() as session:
                        await store_path(session, ensemble_id, outcome)
                await report((index + 1) / row.paths)
            async with database.transaction() as session:
                outcomes = await stored_paths(session, ensemble_id)
                summary = summarise(outcomes, row.initial_capital)
                await complete_ensemble(session, ensemble_id, summary)
        except PERMANENT_ERRORS as exc:
            status = await fail_permanently(database, jobs, claimed, exc)
            log.warning(
                "job failed permanently" if status else "job failed after losing its claim",
                job_id=str(claimed.id),
                attempt=claimed.attempt,
                error=f"{type(exc).__name__}: {exc}",
            )
            return None
        return {
            "ensemble_id": str(ensemble_id),
            "paths": summary.paths,
            "distribution_hash": summary.distribution_hash,
        }

    return handle


def engine_run_handler(
    database: Database,
    environments: EnvironmentFactory,
    queue: JobQueue | None = None,
    clocks: ClockFactory = no_clocks,
) -> Handler:
    """The ``engine.run`` handler. ``queue`` only records a permanent failure; any queue
    over the service's ``job`` table will do."""
    jobs = queue or JobQueue(job)

    async def handle(claimed: Job, report: ProgressReporter) -> dict[str, object] | None:
        # A-NFR-14: every log line of the run carries the job and the portfolio
        portfolio = str(claimed.payload.get("portfolio_id"))
        with bound_contextvars(job_id=str(claimed.id), portfolio_id=portfolio):
            started, outcome = time.monotonic(), "raised"
            log.info("engine run started", attempt=claimed.attempt)
            try:
                result = await run_job(claimed, report)
                outcome = "completed" if result is not None else "failed permanently"
                return result
            finally:
                seconds = round(time.monotonic() - started, 3)
                log.info("engine run ended", outcome=outcome, duration_seconds=seconds)

    async def run_job(claimed: Job, report: ProgressReporter) -> dict[str, object] | None:
        try:
            portfolio_id = uuid.UUID(str(claimed.payload["portfolio_id"]))
            store = PortfolioStore(database, portfolio_id, run_id=claimed.id)
            spec = await store.load_spec()
            environment = environments(spec.environment)
            paced_by = claimed.payload.get("replay_session_id")
            if paced_by is None:
                result = await run_portfolio(spec, environment, store, progress=report)
            else:
                result = await run_paced(spec, environment, store, str(paced_by), report)
        except PERMANENT_ERRORS as exc:
            status = await fail_permanently(database, jobs, claimed, exc)
            log.warning(
                "job failed permanently" if status else "job failed after losing its claim",
                job_id=str(claimed.id),
                attempt=claimed.attempt,
                error=f"{type(exc).__name__}: {exc}",
            )
            return None
        return result.to_json()

    async def run_paced(
        spec: RunSpec,
        environment: MarketEnvironment,
        store: PortfolioStore,
        session_id: str,
        report: ProgressReporter,
    ) -> RunResult:
        if spec.environment.env_type != "replay":
            raise PacedSessionMismatch(
                f"portfolio {spec.portfolio_id} runs on a simulation path; only a replay "
                "can follow a replay session"
            )
        done = 0.0

        async def progress(share: float) -> None:
            nonlocal done
            done = share
            await report(share)

        async def heartbeat() -> None:
            await report(done)

        pacer = Pacer(clocks(session_id), spec.environment.env_id, heartbeat=heartbeat)
        log.info("paced run follows replay session", replay_session_id=session_id)
        return await run_portfolio(spec, environment, store, progress=progress, gate=pacer.wait_for)

    return handle


def build_handlers(
    database: Database,
    environments: EnvironmentFactory = no_environments,
    queue: JobQueue | None = None,
    clocks: ClockFactory = no_clocks,
) -> dict[str, Handler]:
    """Every handler of the service, by job kind."""
    return {
        ENGINE_RUN: engine_run_handler(database, environments, queue, clocks),
        ENGINE_ENSEMBLE: engine_ensemble_handler(database, environments, queue),
    }
