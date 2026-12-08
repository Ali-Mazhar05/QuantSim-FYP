"""B-NFR-11 (NFR-SEC-007): the simulation service's login role reaches only simulation_db.

The deploy wiring is read from ``deploy/compose/docker-compose.yml``: the simulation API, worker
and migrations connect as the role ``simulation`` to the database ``simulation``, which db-init
creates with the same SQL as every other service. That SQL (the very text every deploy runs) is
then applied, the way psql would, for a simulation role and its four sibling services (names
suffixed, so the shared CI server is not touched), twice, since db-init runs before every deploy.
The simulation role connects to its own database and is refused by every other service's and by
the built-in ones. The same approach as ``services/trading/tests/db/test_database_isolation_db.py``.
"""

import asyncio
import os
import re
import textwrap
import uuid
from collections.abc import Coroutine, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import create_async_engine

COMPOSE = Path(__file__).resolve().parents[3] / "deploy" / "compose" / "docker-compose.yml"
SIBLINGS = ("platform", "market", "risk", "trading")


def run[T](coroutine: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coroutine)


def compose_text() -> str:
    return COMPOSE.read_text(encoding="utf-8")


def db_init_sql() -> str:
    """The heredoc db-init feeds psql for every service."""
    found = re.search(r"<<'SQL'\n(.*?)\n[ \t]*SQL\n", compose_text(), re.S)
    assert found, f"no <<'SQL' heredoc in {COMPOSE}"
    return textwrap.dedent(found.group(1))


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def psql_statements(sql: str, variables: dict[str, str]) -> list[tuple[str, bool]]:
    """``(statement, gexec)`` pairs with psql's ``:'var'`` and ``:"var"`` substituted;
    ``gexec`` statements produce the statements to run (psql's ``\\gexec``)."""
    for name, value in variables.items():
        sql = sql.replace(f":'{name}'", _literal(value)).replace(f':"{name}"', _identifier(value))
    assert not re.search(r":['\"]\w+['\"]", sql), f"an unset psql variable is left: {sql}"
    statements: list[tuple[str, bool]] = []
    for body, end in re.findall(r"(.*?)(;|\\gexec)", sql, re.S):
        if body.strip():
            statements.append((body.strip(), end == "\\gexec"))
    return statements


async def execute_autocommit(url: str, statement: str) -> None:
    engine = create_async_engine(url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            await connection.execute(text(statement))
    finally:
        await engine.dispose()


async def apply_db_init(admin_url: str, name: str, password: str) -> None:
    engine = create_async_engine(admin_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            for statement, gexec in psql_statements(db_init_sql(), {"name": name, "pw": password}):
                if not gexec:
                    await connection.execute(text(statement))
                    continue
                for (generated,) in (await connection.execute(text(statement))).all():
                    await connection.execute(text(str(generated)))
    finally:
        await engine.dispose()


async def current_database(url: str) -> str:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            return str(await connection.scalar(text("SELECT current_database()")))
    finally:
        await engine.dispose()


def _url(role: str, password: str, database: str) -> str:
    base = make_url(os.environ["TEST_DATABASE_URL"])
    url = base.set(username=role, password=password, database=database)
    return url.render_as_string(hide_password=False)


@contextmanager
def five_services() -> Iterator[dict[str, str]]:
    """The simulation service and its siblings, set up by db-init: name -> password, the
    simulation one first. Dropped afterwards."""
    admin_url = os.environ["TEST_DATABASE_URL"]
    suffix = uuid.uuid4().hex[:10]
    names = [f"simulation_{suffix}"] + [f"{s}_{suffix}" for s in SIBLINGS]
    services = {name: uuid.uuid4().hex for name in names}
    try:
        for _ in range(2):  # the second pass must change nothing and not fail
            for name, password in services.items():
                run(apply_db_init(admin_url, name, password))
        yield services
    finally:
        for name in services:
            run(execute_autocommit(admin_url, f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
            run(execute_autocommit(admin_url, f'DROP ROLE IF EXISTS "{name}"'))


def test_the_simulation_service_connects_as_its_own_role_to_its_own_database() -> None:
    compose = compose_text()
    urls = re.findall(r"postgresql\+asyncpg://([a-z_]+):[^@\n]*@[^/\s]+/([a-z_]+)", compose)
    assert urls, "no database URLs in the compose file"
    simulation = [(role, db) for role, db in urls if role == "simulation" or db == "simulation"]
    assert simulation, "the simulation service has no database URL"
    assert set(simulation) == {("simulation", "simulation")}, simulation
    # db-init creates that role and database with the shared, isolating SQL
    assert re.search(r'^\s*create simulation "\$\$SIMULATION_DB_PASSWORD"', compose, re.M)
    statements = psql_statements(db_init_sql(), {"name": "simulation", "pw": "secret"})
    joined = " ".join(s for s, _ in statements)
    assert 'REVOKE ALL ON DATABASE "simulation" FROM PUBLIC' in joined
    assert 'GRANT CONNECT, TEMPORARY ON DATABASE "simulation" TO "simulation"' in joined
    closed = sorted(re.findall(r"REVOKE CONNECT ON DATABASE (\w+) FROM PUBLIC", joined))
    assert closed == ["postgres", "template1"]


@pytest.mark.db
def test_the_simulation_role_reaches_only_simulation_db() -> None:
    with five_services() as services:
        (simulation, password), *siblings = services.items()
        assert run(current_database(_url(simulation, password, simulation))) == simulation
        for database in [name for name, _ in siblings] + ["postgres", "template1"]:
            with pytest.raises(DBAPIError) as refused:
                run(current_database(_url(simulation, password, database)))
            assert "permission denied for database" in str(refused.value), refused.value
        # and no sibling's role reaches simulation_db
        for role, role_password in siblings:
            assert run(current_database(_url(role, role_password, role))) == role
            with pytest.raises(DBAPIError) as refused:
                run(current_database(_url(role, role_password, simulation)))
            assert "permission denied for database" in str(refused.value), refused.value
