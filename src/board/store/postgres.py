"""The Postgres Board's processes share: the engine, `board migrate`, the start's check that the schema is the image's
head and the readiness check. The migration under its advisory lock and the head check are predecessors that
overnightworks/webauth#973 replaces.

The URL names no password and the password file holds only it; neither value reaches a log or an error line: the engine
hides statement parameters and never sets `echo`, which keeps `sqlalchemy.engine` at SQLAlchemy's default WARNING (its
INFO lines print statements and its DEBUG lines rows), and a failure of the database is reported by what failed, never
by the driver's text, which quotes the host and the parameters.
"""

import asyncio
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError

from board.config.secret_files import StartRefusedError, read_secret_file
from board.config.settings import setting_name

if TYPE_CHECKING:
    from collections.abc import Generator

    from sqlalchemy import Connection

    from board.config.settings import DatabaseSettings

MIGRATIONS_DIRECTORY = Path(__file__).parent / "migrations"

# Serialises concurrent `board migrate` runs; any integer shared by every process that takes the lock does.
MIGRATION_LOCK_KEY = 7_426_113_601
POSTGRES_DRIVER = "postgresql+psycopg"
# A pod holds at most pool_size + max_overflow connections for the requests plus the readiness check's one, ten in all,
# so the database's connection limit is sized from these.
DATABASE_POOL_SIZE = 5
DATABASE_POOL_OVERFLOW = 4
# How long a request waits for a free pooled connection.
DATABASE_POOL_TIMEOUT_SECONDS = 10
# Bounds a connection attempt to a database that is down or silent; libpq takes whole seconds.
DATABASE_CONNECT_TIMEOUT_SECONDS = 5
# Bounds the whole readiness check, connect and query: a healthy database answers in milliseconds, and a stalled one
# would hold the check for good.
DATABASE_CHECK_DEADLINE_SECONDS = 2


@contextmanager
def database_engine(settings: DatabaseSettings) -> Generator[Engine]:
    """The engine on the settings' URL with the password from its file; it connects on first use and ends with the
    block."""
    password = read_secret_file(settings.database_password_file, setting_name("database_password_file"))
    url = make_url(settings.database_url).set(drivername=POSTGRES_DRIVER, password=password.get_secret_value())
    engine = create_engine(
        url,
        pool_size=DATABASE_POOL_SIZE,
        max_overflow=DATABASE_POOL_OVERFLOW,
        pool_timeout=DATABASE_POOL_TIMEOUT_SECONDS,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": DATABASE_CONNECT_TIMEOUT_SECONDS},
    )
    try:
        yield engine
    finally:
        engine.dispose()


def _alembic_config() -> Config:
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIRECTORY))
    return config


@cache
def _head_revision() -> str | None:
    """The newest revision, which the migration files fix for the life of the process."""
    return ScriptDirectory.from_config(_alembic_config()).get_current_head()


def _refuse_a_schema_this_image_does_not_know(connection: Connection) -> None:
    known = {script.revision for script in ScriptDirectory.from_config(_alembic_config()).walk_revisions()}
    if not set(MigrationContext.configure(connection).get_current_heads()) <= known:
        raise StartRefusedError("the database is at a schema this image does not know; a newer image migrated it")


@contextmanager
def _connection_to_an_answering_database(engine: Engine) -> Generator[Connection]:
    """The engine's connection; a database that does not answer or refuses the login is refused in a line that names
    the two settings that decide it, since the driver's own text quotes the host, the port and the database user and
    tells nothing apart that the line may rely on."""
    try:
        connection = engine.connect()
    except SQLAlchemyError:
        raise StartRefusedError(
            f"the database does not answer or refuses the login; check {setting_name('database_url')}"
            f" and {setting_name('database_password_file')}"
        ) from None
    with connection:
        yield connection


def migrate(engine: Engine) -> None:
    """Bring the database to head; concurrent runs wait for one another on a Postgres advisory lock."""
    config = _alembic_config()
    with _connection_to_an_answering_database(engine) as connection:
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
        connection.commit()
        try:
            _refuse_a_schema_this_image_does_not_know(connection)
            # Ends the read's transaction, so that the migration's own commits are not folded into it.
            connection.rollback()
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        finally:
            connection.rollback()
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})
            connection.commit()


def require_head(engine: Engine) -> None:
    """Refuses a start on a database that is not at this image's head, in a line that names the command."""
    with _connection_to_an_answering_database(engine) as connection:
        _refuse_a_schema_this_image_does_not_know(connection)
        heads = MigrationContext.configure(connection).get_current_heads()
    if heads != (_head_revision(),):
        raise StartRefusedError("the database is not at this image's schema; run board migrate")


class DatabaseReadiness:
    """Whether the database answers a query now. The readiness path is public, so probes that arrive while a check runs
    share its answer, which holds the cost to the database at one connection however many probes arrive. Each check
    opens a connection of its own and has a deadline on connect and query together: a database that stalls instead of
    refusing ends in "no" at the deadline, the check closes its connection, and the next probe opens a fresh one."""

    def __init__(self, engine: Engine) -> None:
        _, self._connect_options = engine.dialect.create_connect_args(engine.url)
        # The adapters are the engine's own and mean nothing to the check's connection.
        self._connect_options.pop("context", None)
        self._check: asyncio.Task[bool] | None = None

    async def __call__(self) -> bool:
        if self._check is None or self._check.done():
            self._check = asyncio.create_task(self._ask())
        return await asyncio.shield(self._check)

    async def _ask(self) -> bool:
        deadline = asyncio.get_running_loop().time() + DATABASE_CHECK_DEADLINE_SECONDS
        try:
            async with asyncio.timeout_at(deadline):
                connection = await psycopg.AsyncConnection.connect(**self._connect_options, autocommit=True)
        except psycopg.Error, OSError, TimeoutError:
            return False
        try:
            return await self._answers_before(connection, deadline)
        except psycopg.Error, OSError:
            return False
        finally:
            # Not `async with`: its exit rolls back first, which a stalled connection never answers.
            await connection.close()

    @staticmethod
    async def _answers_before(connection: psycopg.AsyncConnection, deadline: float) -> bool:
        query = asyncio.ensure_future(connection.execute("SELECT 1"))
        try:
            await asyncio.wait({query}, timeout=max(0.0, deadline - asyncio.get_running_loop().time()))
            if not query.done():
                return False
            query.result()
            return True
        finally:
            if not query.done():
                # Cancelling the query would make the driver cancel it on the server and wait up to ten seconds more
                # for that; a connection the driver finds closed has nothing to cancel.
                connection.pgconn.finish()
                query.cancel()
