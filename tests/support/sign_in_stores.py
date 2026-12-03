"""Production's sign-in transaction built in a process of its own, as webauth's store contract needs it."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from board.config.settings import DatabaseSettings
from board.store.accounts import LoggingAuditSink
from board.store.postgres import PostgresSignIn, create_database_engine

if TYPE_CHECKING:
    from pathlib import Path

    from webauth.ports import SignInTransaction


@dataclass(frozen=True)
class SignInTransactionOver:
    """Builds the sign-in transaction over the database a process that shares nothing with the test's reaches."""

    database_url: str
    password_file: Path

    def __call__(self) -> SignInTransaction:
        engine = create_database_engine(
            DatabaseSettings(database_url=self.database_url, database_password_file=self.password_file)
        )
        return PostgresSignIn(engine, LoggingAuditSink()).sign_in_transaction
