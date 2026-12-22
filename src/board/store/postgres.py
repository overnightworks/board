"""The Postgres Board's processes share: the engine, `board migrate`, the start's check that the image may run on the
schema, the readiness check and the sign-in's two transactions and the sweep of expired sessions.

An image runs on a schema at its own head, and on one a newer image migrated while the release floor names a revision
the image has among its migrations.

The URL names no password and the password file holds only it; neither value reaches a log or an error line: the engine
hides statement parameters and never sets `echo`, which keeps `sqlalchemy.engine` at SQLAlchemy's default WARNING (its
INFO lines print statements and its DEBUG lines rows), and a failure of the database is reported by what failed, never
by the driver's text, which quotes the host and the parameters.
"""

import asyncio
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import Engine, create_engine, inspect, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from webauth.postgres import PostgresSessionStore, database_errors_as_store_errors, delete_expired, sign_in_entry

from board.config.secret_files import StartRefusedError, read_secret_file
from board.config.settings import DATABASE_PASSWORD_FILE_SETTING, DATABASE_URL_SETTING
from board.store.accounts import PostgresSubjectUserStore
from board.store.schema import release_floor, sessions

if TYPE_CHECKING:
    from collections.abc import Generator
    from datetime import datetime

    from sqlalchemy import Connection
    from webauth.ports import AuditSink, SessionRecordStore, SignInStores

    from board.config.settings import DatabaseSettings

MIGRATIONS_DIRECTORY = Path(__file__).parent / "migrations"

# Serialises concurrent `board migrate` runs; any integer shared by every process that takes the lock does.
MIGRATION_LOCK_KEY = 7_426_113_601
# Serialises the sign-in entries of every pod on the database; distinct from the migration's key.
SIGN_IN_LOCK_KEY = 7_426_113_602
POSTGRES_DRIVER = "postgresql+psycopg"
# A pod holds at most pool_size + max_overflow connections for the requests plus the readiness check's one, ten in all,
# so the database's connection limit is sized from these.
DATABASE_POOL_SIZE = 5
DATABASE_POOL_OVERFLOW = 4
# How long a request waits for a free pooled connection.
DATABASE_POOL_TIMEOUT_SECONDS = 10
# Bounds a connection attempt to a database that is down or silent; libpq takes whole seconds.
DATABASE_CONNECT_TIMEOUT_SECONDS = 5
# Bounds any single SQL statement or lock wait on a served connection; `board migrate` leaves both unbounded.
DATABASE_STATEMENT_TIMEOUT = timedelta(seconds=10)
DATABASE_LOCK_TIMEOUT = timedelta(seconds=5)
# TCP keepalives on every pooled connection so a half-open or silent server drops it instead of pinning a pool slot;
# libpq takes whole seconds.
DATABASE_KEEPALIVES_IDLE_SECONDS = 10
DATABASE_KEEPALIVES_INTERVAL_SECONDS = 5
DATABASE_KEEPALIVES_COUNT = 3
# Bounds the whole readiness check, connect and query: a healthy database answers in milliseconds, and a stalled one
# would hold the check for good.
DATABASE_CHECK_DEADLINE_SECONDS = 2


def _milliseconds_of(bound: timedelta) -> int:
    """A bound in the whole milliseconds a Postgres timeout takes, at least one."""
    return max(1, (bound + timedelta(microseconds=999)) // timedelta(milliseconds=1))


def create_database_engine(
    settings: DatabaseSettings,
    *,
    statement_timeout: timedelta | None = DATABASE_STATEMENT_TIMEOUT,
    lock_timeout: timedelta | None = DATABASE_LOCK_TIMEOUT,
) -> Engine:
    """The engine on the settings' URL with the password from its file; it connects on first use.

    Each session cancels a statement past `statement_timeout` and a lock wait past `lock_timeout`; passing `None`
    leaves that bound off, as `board migrate` does so a migration and its wait for another run as long as they take.
    """
    password = read_secret_file(settings.database_password_file, DATABASE_PASSWORD_FILE_SETTING)
    url = make_url(settings.database_url).set(drivername=POSTGRES_DRIVER, password=password.get_secret_value())
    connect_args: dict[str, object] = {
        "connect_timeout": DATABASE_CONNECT_TIMEOUT_SECONDS,
        "keepalives": 1,
        "keepalives_idle": DATABASE_KEEPALIVES_IDLE_SECONDS,
        "keepalives_interval": DATABASE_KEEPALIVES_INTERVAL_SECONDS,
        "keepalives_count": DATABASE_KEEPALIVES_COUNT,
    }
    server_options = [
        f"-c {name}={_milliseconds_of(bound)}"
        for name, bound in (("statement_timeout", statement_timeout), ("lock_timeout", lock_timeout))
        if bound is not None
    ]
    if server_options:
        connect_args["options"] = " ".join(server_options)
    return create_engine(
        url,
        pool_size=DATABASE_POOL_SIZE,
        max_overflow=DATABASE_POOL_OVERFLOW,
        pool_timeout=DATABASE_POOL_TIMEOUT_SECONDS,
        pool_pre_ping=True,
        hide_parameters=True,
        connect_args=connect_args,
    )


@contextmanager
def database_engine(
    settings: DatabaseSettings,
    *,
    statement_timeout: timedelta | None = DATABASE_STATEMENT_TIMEOUT,
    lock_timeout: timedelta | None = DATABASE_LOCK_TIMEOUT,
) -> Generator[Engine]:
    """The engine of `create_database_engine`, which ends with the block."""
    engine = create_database_engine(settings, statement_timeout=statement_timeout, lock_timeout=lock_timeout)
    try:
        yield engine
    finally:
        engine.dispose()


def alembic_config() -> Config:
    """This image's migration chain."""
    config = Config()
    config.set_main_option("script_location", str(MIGRATIONS_DIRECTORY))
    return config


@cache
def _head_revision() -> str | None:
    """The newest revision, which the migration files fix for the life of the process."""
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


def _current_heads(connection: Connection) -> tuple[str, ...]:
    return MigrationContext.configure(connection).get_current_heads()


def _migrated_by_a_newer_image(connection: Connection, heads: tuple[str, ...]) -> bool:
    """Whether `heads`, the database's revisions, hold one this image does not know while the release floor lets this
    image run on it. A floor this image does not have, or none, is refused.

    `heads` are read before the floor: the floor only rises, so a floor read after them is at least as strict as they
    ask, while the other order could pair an old floor with a newer revision and let an image run that may not.
    """
    known = {script.revision for script in ScriptDirectory.from_config(alembic_config()).walk_revisions()}
    if set(heads) <= known:
        return False
    floor = (
        connection.execute(select(release_floor.c.revision)).scalar_one_or_none()
        if inspect(connection).has_table(release_floor.name)
        else None
    )
    if floor is None:
        raise StartRefusedError(
            "the database is at a schema this image does not know, and nothing in it says which images may run on it;"
            f" check that {DATABASE_URL_SETTING} names Board's database"
        )
    if floor not in known:
        raise StartRefusedError(
            f"a newer image migrated the database, and only an image that has schema revision {floor} may run on it;"
            f" this image ends at {_head_revision()}, so start the newer image again"
        )
    return True


@contextmanager
def _connection_to_an_answering_database(engine: Engine) -> Generator[Connection]:
    """The engine's connection; a database that does not answer or refuses the login is refused in a line that names
    the two settings that decide it, since the driver's own text quotes the host, the port and the database user and
    tells nothing apart that the line may rely on."""
    try:
        connection = engine.connect()
    except SQLAlchemyError:
        raise StartRefusedError(
            f"the database does not answer or refuses the login; check {DATABASE_URL_SETTING}"
            f" and {DATABASE_PASSWORD_FILE_SETTING}"
        ) from None
    with connection:
        yield connection


def migrate(engine: Engine) -> None:
    """Bring the database to head; concurrent runs wait for one another on a Postgres advisory lock. A database a newer
    image migrated is left as it is where this image may run on it."""
    config = alembic_config()
    with _connection_to_an_answering_database(engine) as connection:
        connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
        connection.commit()
        try:
            if not _migrated_by_a_newer_image(connection, _current_heads(connection)):
                # Ends the read's transaction, so that the migration's own commits are not folded into it.
                connection.rollback()
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
        finally:
            connection.rollback()
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})
            connection.commit()


def require_schema(engine: Engine) -> None:
    """Refuses a start on a database this image may not run on: one that is behind its head, in a line that names
    `board migrate`, and one a newer image migrated past what the release floor admits."""
    with _connection_to_an_answering_database(engine) as connection:
        heads = _current_heads(connection)
        if _migrated_by_a_newer_image(connection, heads):
            return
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
            try:
                return await self._answers_before(connection, deadline)
            finally:
                # Not `async with`: its exit rolls back first, which a stalled connection never answers.
                await connection.close()
        except psycopg.Error, OSError:  # TimeoutError is an OSError
            return False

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


@dataclass(frozen=True)
class PostgresSignIn:
    """The two transactions webauth asks of the host, over the engine's database.

    Each is `database_errors_as_store_errors()` around `engine.begin()`: a database that cannot be reached at open or
    commit raises `StoreUnavailableError`, which webauth answers with 503, and every other database failure raises
    `SessionStoreError`. A sign-in entry takes the advisory lock of every pod first, and the audit events of a block
    that ends without an exception reach the sink before the commit.
    """

    engine: Engine
    audit: AuditSink

    @contextmanager
    def sign_in_transaction(self) -> Generator[SignInStores]:
        with self.account_entry() as (_, _, stores):
            yield stores

    @contextmanager
    def account_entry(self) -> Generator[tuple[Connection, PostgresSubjectUserStore, SignInStores]]:
        """One sign-in entry with its connection, which lets a caller write what belongs to the account in the same
        transaction, and Board's account store, which holds the delete that webauth's port lacks."""
        with database_errors_as_store_errors(), self.engine.begin() as connection:
            accounts = PostgresSubjectUserStore(connection)
            with sign_in_entry(
                connection,
                advisory_lock_key=SIGN_IN_LOCK_KEY,
                accounts=accounts,
                audit=self.audit,
                sessions_table=sessions,
            ) as stores:
                yield connection, accounts, stores

    @contextmanager
    def session_transaction(self) -> Generator[SessionRecordStore]:
        with database_errors_as_store_errors(), self.engine.begin() as connection:
            yield PostgresSessionStore(connection, PostgresSubjectUserStore(connection), sessions)


def delete_expired_sessions(engine: Engine, now: datetime) -> int:
    """Deletes every session that ended before `now`, a timezone-aware instant, in a transaction of its own, and answers
    how many went. A database that fails raises `StoreUnavailableError` or `SessionStoreError`."""
    with database_errors_as_store_errors(), engine.begin() as connection:
        return delete_expired(connection, sessions, now)
