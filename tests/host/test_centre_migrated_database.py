"""Who the centre counts as present, over a migrated database: an account holds a live session exactly when webauth's
session gate admits the session it opened, whatever the row's times say."""

from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient
from webauth.config import installed_web_auth_config
from webauth.postgres import stored_key
from webauth_testing import signed_in_session

from board.config.settings import read_database_settings
from board.host.sign_in import SESSION_LIFETIME_SECONDS
from board.store.accounts import LoggingAuditSink
from board.store.centre import accounts_with_a_live_session
from board.store.postgres import PostgresSignIn, database_engine
from tests.support.people import seed_account
from tests.support.serve import serve_and_run
from tests.support.sign_in import PUBLIC_ORIGIN

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import FastAPI
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

SUBJECT = "subject-anna"
ACCOUNT_PATH = "/api/account"
SESSION_LIFETIME = timedelta(seconds=SESSION_LIFETIME_SECONDS)
MINUTES = timedelta(minutes=10)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


@pytest.mark.parametrize(
    ("created", "expires", "live"),
    [
        pytest.param(-MINUTES, SESSION_LIFETIME - 2 * MINUTES, True, id="live"),
        pytest.param(-SESSION_LIFETIME, -MINUTES, False, id="past-its-expiry"),
        pytest.param(MINUTES, SESSION_LIFETIME, False, id="created-ahead-of-the-clock"),
        pytest.param(-MINUTES, SESSION_LIFETIME + MINUTES, False, id="expiry-beyond-the-idle-window"),
        pytest.param(-SESSION_LIFETIME - MINUTES, MINUTES, False, id="older-than-the-absolute-cap"),
    ],
)
def test_an_account_holds_a_live_session_exactly_when_the_session_gate_admits_the_session(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    created: timedelta,
    expires: timedelta,
    live: bool,
) -> None:
    seed_account(migrated_database, SUBJECT)

    def read_and_ask(app: FastAPI) -> None:
        config = installed_web_auth_config(app)
        now = datetime.fromtimestamp(config.wall_clock(), UTC)
        with database_engine(read_database_settings()) as engine:
            opened = signed_in_session(PostgresSignIn(engine, LoggingAuditSink()).sign_in_transaction, config, SUBJECT)
            with migrated_database.connect() as connection:
                connection.execute(
                    "UPDATE sessions SET created_at = %s, expires_at = %s WHERE id_hash = %s",
                    [now + created, now + expires, stored_key(opened.session_id)],
                )
            counted = SUBJECT in accounts_with_a_live_session(engine, now, config.session_lifetime)
        with TestClient(app, base_url=PUBLIC_ORIGIN, follow_redirects=False, cookies=dict(opened.cookies)) as client:
            admitted = client.get(ACCOUNT_PATH).status_code == HTTPStatus.OK

        assert (counted, admitted) == (live, live)

    serve_and_run(build_directory, issuer, read_and_ask)
