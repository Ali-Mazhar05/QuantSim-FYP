import asyncio
import os
import uuid
from collections.abc import Coroutine, Iterator
from pathlib import Path
from typing import Any

import pytest
from alembic import command
from alembic.config import Config
from hypothesis import settings as hypothesis_settings
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

from qs_risk.settings import RiskSettings

SERVICE_ROOT = Path(__file__).resolve().parents[1]

# 200 examples per property (C-NFR-04), derandomised so CI and local runs are the same.
# Imported under another name: "settings" is the service settings fixture below
hypothesis_settings.register_profile("qs", max_examples=200, derandomize=True, deadline=None)
hypothesis_settings.load_profile("qs")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Skip database tests when no database is available (CI always provides one)."""
    if os.environ.get("TEST_DATABASE_URL"):
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL is not set")
    for item in items:
        # The marker itself, not the keyword: tests/db would match every test inside it
        if item.get_closest_marker("db") is not None:
            item.add_marker(skip)


def run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    """Run async database code from a synchronous test (Alembic runs its own loop)."""
    return asyncio.run(coroutine)


async def _execute_autocommit(url: str, statement: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


@pytest.fixture(scope="session")
def migrated_database_url() -> Iterator[str]:
    """A brand-new database built by running every migration, dropped afterwards.

    The TimescaleDB extension is created here, as the superuser, the way db-init does in
    deployed environments: the migrations never create or drop it.
    """
    base_url = os.environ["TEST_DATABASE_URL"]
    name = f"risk_test_{uuid.uuid4().hex[:12]}"
    run(_execute_autocommit(base_url, f'CREATE DATABASE "{name}"'))
    url = make_url(base_url).set(database=name).render_as_string(hide_password=False)
    run(_execute_autocommit(url, "CREATE EXTENSION IF NOT EXISTS timescaledb"))

    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url
    try:
        config = Config(str(SERVICE_ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(SERVICE_ROOT / "migrations"))
        command.upgrade(config, "head")
        yield url
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous
        run(_execute_autocommit(base_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))


@pytest.fixture
def settings() -> RiskSettings:
    return RiskSettings(
        database_url=SecretStr("postgresql+asyncpg://unused:unused@127.0.0.1:1/unused"),
        redis_url=SecretStr("redis://127.0.0.1:1/0"),
        auth_jwks_url="http://127.0.0.1:1/jwks.json",
        content_hash="test-hash",
    )
