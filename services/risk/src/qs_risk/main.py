"""Builds the Risk service application.

``uvicorn --factory qs_risk.main:create`` reads the settings from the environment; tests
call :func:`build_app` with their own pieces. With ``QS_EMBEDDED_WORKERS=true`` (DEV) the
job worker and the outbox relay run inside this process instead of their own containers.
"""

from collections.abc import Mapping

from fastapi import FastAPI

from qs_risk.api import build_routers
from qs_risk.composition import build_handlers, correlation_source
from qs_risk.jobs import HANDLERS, job_queue
from qs_risk.ports import CorrelationSource
from qs_risk.settings import RiskSettings
from qs_template import Database, ReadinessCheck, create_app
from qs_template.auth import Authenticator
from qs_template.background import BackgroundTasks
from qs_template.jobs import Handler, Worker
from qs_template.kafka import KafkaPublisher
from qs_template.messaging import OutboxRelay
from qs_template.revocation import RevocationList


def embedded_loops(
    settings: RiskSettings, database: Database, handlers: Mapping[str, Handler] = HANDLERS
) -> BackgroundTasks:
    """The worker and relay loops this process runs when embedded mode is on."""
    tasks = BackgroundTasks()
    if not settings.embedded_workers:
        return tasks
    worker = Worker(database, job_queue(settings), handlers, poll_seconds=settings.job_poll_seconds)
    tasks.add("worker", worker.run, worker.stop)
    if settings.kafka_bootstrap_servers:
        servers = settings.kafka_bootstrap_servers
        relays: list[OutboxRelay] = []

        async def relay_loop() -> None:
            # Created here, inside the running loop, so nothing connects before startup
            publisher = KafkaPublisher(servers, client_id="risk-relay")
            relay = OutboxRelay(database, publisher)
            relays.append(relay)
            await publisher.start()
            try:
                await relay.run()
            finally:
                await publisher.stop()

        def stop_relay() -> None:
            for relay in relays:
                relay.stop()

        tasks.add("relay", relay_loop, stop_relay)
    return tasks


def build_app(
    settings: RiskSettings,
    *,
    database: Database | None = None,
    revocations: RevocationList | None = None,
    authenticator: Authenticator | None = None,
    source: CorrelationSource | None = None,
) -> FastAPI:
    """``source`` is where TDA analyses read their correlations; left out, it comes from the
    settings (:func:`correlation_source`). Without one, POST /tda/analyses answers 503 and the
    job is not registered."""
    database = database or Database(settings)
    revocations = revocations or RevocationList.from_url(settings.redis_url.get_secret_value())
    auth = authenticator or Authenticator(settings, is_revoked=revocations.is_revoked)
    source = source if source is not None else correlation_source(settings)
    loops = embedded_loops(settings, database, build_handlers(settings, database, source))
    return create_app(
        settings,
        database=database,
        routers=build_routers(auth=auth, database=database, settings=settings, source=source),
        readiness_checks=[ReadinessCheck("redis", revocations.ping)],
        on_startup=[loops.start],
        on_shutdown=[loops.stop, revocations.close],
    )


def create() -> FastAPI:
    return build_app(RiskSettings())
