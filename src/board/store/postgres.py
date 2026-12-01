"""The Postgres Board's processes share: the engine, `board migrate`, the start's check that the schema is the image's
head and the readiness check. The migration under its advisory lock and the head check are predecessors that
overnightworks/webauth#973 replaces.

The URL names no password and the password file holds only it; neither value reaches a log or an error line: the engine
hides statement parameters and never sets `echo`, which keeps `sqlalchemy.engine` at SQLAlchemy's default WARNING (its
INFO lines print statements and its DEBUG lines rows), and a failure of the database is reported by what failed, never
by the driver's text, which quotes the host and the parameters.
"""

import threading
from concurrent.futures import Future
from contextlib import contextmanager
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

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
    from sqlalchemy.engine import URL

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


def _create_engine(url: URL, *, pool_size: int, max_overflow: int, pool_timeout: int) -> Engine:
    """The one place the engine's options are set, for the requests' engine and the readiness check's."""
    return create_engine(
        url,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_timeout=pool_timeout,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args={"connect_timeout": DATABASE_CONNECT_TIMEOUT_SECONDS},
    )


@contextmanager
def database_engine(settings: DatabaseSettings) -> Generator[Engine]:
    """The engine on the settings' URL with the password from its file; it connects on first use and ends with the
    block."""
    password = read_secret_file(settings.database_password_file, setting_name("database_password_file"))
    url = make_url(settings.database_url).set(drivername=POSTGRES_DRIVER, password=password.get_secret_value())
    engine = _create_engine(
        url,
        pool_size=DATABASE_POOL_SIZE,
        max_overflow=DATABASE_POOL_OVERFLOW,
        pool_timeout=DATABASE_POOL_TIMEOUT_SECONDS,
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
        _refuse_a_schema_this_image_does_not_know(connection)
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
        connection.commit()
        try:
            config.attributes["connection"] = connection
            command.upgrade(config, "head")
        finally:
            connection.rollback()
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})
            connection.commit()


def require_head(engine: Engine) -> None:
    """Refuses a start on a database that is not at this image's head, in a line that names the command."""
    with _connection_to_an_answering_database(engine) as connection:
        heads = MigrationContext.configure(connection).get_current_heads()
    if heads != (_head_revision(),):
        raise StartRefusedError("the database is not at this image's schema; run board migrate")


class DatabaseReadiness:
    """Whether the database answers a query now. The readiness path is public, so the check has a connection pool of
    one, which holds a probe's cost to the database at one connection however many probes arrive, and a deadline on
    connect and query together: a database that stalls instead of refusing ends in "no" at the deadline, and the check
    that outlives it keeps the one connection until it ends, so later probes answer "no" too."""

    def __init__(self, engine: Engine) -> None:
        self._engine = _create_engine(
            engine.url, pool_size=1, max_overflow=0, pool_timeout=DATABASE_CHECK_DEADLINE_SECONDS
        )

    def __call__(self) -> bool:
        answer: Future[bool] = Future()
        threading.Thread(target=self._ask, args=(answer,), daemon=True).start()
        try:
            return answer.result(timeout=DATABASE_CHECK_DEADLINE_SECONDS)
        except TimeoutError:
            return False

    def close(self) -> None:
        self._engine.dispose()

    def _ask(self, answer: Future[bool]) -> None:
        try:
            with self._engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError:
            answer.set_result(False)
        else:
            answer.set_result(True)
