"""Builds the Trading service application.

``uvicorn --factory qs_trading.main:create`` reads the settings from the environment; tests
call :func:`build_app` with their own pieces. With ``QS_EMBEDDED_WORKERS=true`` (DEV) the
job worker and the outbox relay run inside this process instead of their own containers;
``QS_TRADING_DEMO_ENVIRONMENTS`` (LOCAL and DEV) lets that worker run portfolios over the
bundled demo environments, and ``QS_TRADING_DEMO_FEEDS`` (LOCAL and DEV) mounts the stand-in
for Lane B's feeds at ``/demo-feeds`` (see :mod:`qs_trading.demo.feeds`).
"""

from fastapi import FastAPI

from qs_template import Database, ReadinessCheck, create_app
from qs_template.auth import Authenticator
from qs_template.background import BackgroundTasks
from qs_template.jobs import Worker
from qs_template.kafka import KafkaPublisher
from qs_template.messaging import OutboxRelay
from qs_template.revocation import RevocationList
from qs_trading.api import build_routers
from qs_trading.demo.feeds import demo_feeds_app
from qs_trading.jobs import (
    build_handlers,
    environment_factory,
    job_queue,
    session_clocks,
)
from qs_trading.settings import TradingSettings


def embedded_loops(settings: TradingSettings, database: Database) -> BackgroundTasks:
    """The worker and relay loops this process runs when embedded mode is on."""
    tasks = BackgroundTasks()
    if not settings.embedded_workers:
        return tasks
    worker = Worker(
        database,
        job_queue(settings),
        build_handlers(database, environment_factory(settings), clocks=session_clocks(settings)),
        poll_seconds=settings.job_poll_seconds,
    )
    tasks.add("worker", worker.run, worker.stop)
    if settings.kafka_bootstrap_servers:
        servers = settings.kafka_bootstrap_servers
        relays: list[OutboxRelay] = []

        async def relay_loop() -> None:
            # Created here, inside the running loop, so nothing connects before startup
            publisher = KafkaPublisher(servers, client_id="trading-relay")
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
    settings: TradingSettings,
    *,
    database: Database | None = None,
    revocations: RevocationList | None = None,
    authenticator: Authenticator | None = None,
) -> FastAPI:
    database = database or Database(settings)
    revocations = revocations or RevocationList.from_url(settings.redis_url.get_secret_value())
    auth = authenticator or Authenticator(settings, is_revoked=revocations.is_revoked)
    loops = embedded_loops(settings, database)
    app = create_app(
        settings,
        database=database,
        routers=build_routers(
            auth=auth,
            database=database,
            queue=job_queue(settings),
            demo_environments=settings.trading_demo_environments,
        ),
        readiness_checks=[ReadinessCheck("redis", revocations.ping)],
        on_startup=[loops.start],
        on_shutdown=[loops.stop, revocations.close],
    )
    if settings.trading_demo_feeds:
        # Not under /api/trading, so the gateway never exposes it: only the worker calls it
        app.mount("/demo-feeds", demo_feeds_app())
    return app


def create() -> FastAPI:
    return build_app(TradingSettings())
