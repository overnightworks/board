"""A database of its own on the Postgres the run provides, created before a test and dropped after it."""

import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, LiteralString
from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from psycopg import sql

from board.config.settings import DATABASE_PASSWORD_FILE_SETTING, DATABASE_URL_SETTING
from tests.support.store_url import store_url

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from psycopg.rows import TupleRow

POSTGRES_URL_VARIABLE = "BOARD_TEST_POSTGRES_URL"

LIST_VERSIONS: Final = "SELECT version_num FROM alembic_version"
LIST_TABLES: Final = """
    SELECT table_name FROM information_schema.tables WHERE table_schema = 'public' ORDER BY table_name
"""
WAITING_FOR_ADVISORY_LOCK: Final = """
    SELECT count(*) FROM pg_locks
    WHERE locktype = 'advisory' AND NOT granted
      AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
"""
WAITING_FOR_A_LOCK: Final = """
    SELECT count(*) FROM pg_stat_activity
    WHERE datname = current_database() AND wait_event_type = 'Lock'
"""


def database_environment(url: str, password_file: Path) -> dict[str, str]:
    """The environment `board` reads that names the database and the file holding its password."""
    return {DATABASE_URL_SETTING: url, DATABASE_PASSWORD_FILE_SETTING: str(password_file)}


@dataclass(frozen=True)
class ScratchDatabase:
    """Board's two database settings for the database, and the password for the test's own connections."""

    url: str
    password_file: Path
    password: str

    @property
    def environment(self) -> dict[str, str]:
        return database_environment(self.url, self.password_file)

    def connect(self) -> psycopg.Connection[TupleRow]:
        return psycopg.connect(self.url, password=self.password, autocommit=True)

    def rows(self, statement: LiteralString) -> list[TupleRow]:
        with self.connect() as connection:
            return connection.execute(statement).fetchall()

    def tables(self) -> list[str]:
        return [table for (table,) in self.rows(LIST_TABLES)]

    def versions(self) -> list[str]:
        return [version for (version,) in self.rows(LIST_VERSIONS)]

    def waiting_for_advisory_lock(self) -> int:
        """How many connections to this database wait for an advisory lock; a lock wait on another database of the
        shared server does not count."""
        [(waiting,)] = self.rows(WAITING_FOR_ADVISORY_LOCK)
        return waiting

    def waiting_for_a_lock(self) -> int:
        """How many connections to this database wait for a lock, of a row, a transaction or an advisory one."""
        [(waiting,)] = self.rows(WAITING_FOR_A_LOCK)
        return waiting


def postgres_server_url() -> str:
    return store_url(POSTGRES_URL_VARIABLE, "Postgres")


@contextlib.contextmanager
def scratch_database(worker_id: str, directory: Path) -> Generator[ScratchDatabase]:
    """A new empty database on the server, named for the test worker, and dropped on exit with any connection to it."""
    server_url = postgres_server_url()
    server = urlsplit(server_url)
    name = f"board_{worker_id}_{uuid4().hex[:12]}"
    password = server.password or ""
    password_file = directory / "scratch-database-password"
    password_file.write_text(password + "\n")
    database = ScratchDatabase(
        url=server._replace(netloc=f"{server.username}@{server.hostname}:{server.port}", path=f"/{name}").geturl(),
        password_file=password_file,
        password=password,
    )
    with psycopg.connect(server_url, autocommit=True) as administrator:
        administrator.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            yield database
        finally:
            administrator.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
