"""Who the centre counts as present, over a migrated database: an account holds a live session exactly when webauth's
session gate admits the session it opened, whatever the row's times say."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from fastapi.testclient import TestClient
from webauth.config import installed_web_auth_config
from webauth.postgres import stored_key
from webauth_testing import signed_in_session

from board.store.accounts import LoggingAuditSink
from board.store.centre import accounts_with_a_live_session
from board.store.postgres import PostgresSignIn
from board.web.account import ACCOUNT_PATH
from tests.support.people import seed_account
from tests.support.serve import serve_and_run
from tests.support.sign_in import PUBLIC_ORIGIN

if TYPE_CHECKING:
    from pathlib import Path

    from fastapi import FastAPI
    from sqlalchemy import Engine
    from webauth.config import SessionLifetime
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

SUBJECT = "subject-anna"
MINUTES = timedelta(minutes=10)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


class Window(Enum):
    """The span of the gate's lifetime a session's time is measured from."""

    NONE = auto()
    IDLE = auto()
    ABSOLUTE = auto()


@dataclass(frozen=True)
class Moment:
    """A time relative to now: `shift` from `ahead` times a window of the gate's lifetime."""

    window: Window
    shift: timedelta
    ahead: int = 1

    def offset_from_now(self, lifetime: SessionLifetime) -> timedelta:
        spans = {
            Window.NONE: timedelta(),
            Window.IDLE: timedelta(seconds=lifetime.idle_seconds),
            Window.ABSOLUTE: timedelta(seconds=lifetime.absolute_max_age_seconds),
        }
        return self.ahead * spans[self.window] + self.shift


@pytest.mark.parametrize(
    ("created", "expires", "live"),
    [
        pytest.param(Moment(Window.NONE, -MINUTES), Moment(Window.IDLE, -2 * MINUTES), True, id="live"),
        pytest.param(
            Moment(Window.ABSOLUTE, timedelta(0), -1), Moment(Window.NONE, -MINUTES), False, id="past-its-expiry"
        ),
        pytest.param(
            Moment(Window.NONE, MINUTES), Moment(Window.IDLE, timedelta(0)), False, id="created-ahead-of-the-clock"
        ),
        pytest.param(
            Moment(Window.NONE, -MINUTES), Moment(Window.IDLE, MINUTES), False, id="expiry-beyond-the-idle-window"
        ),
        pytest.param(
            Moment(Window.ABSOLUTE, -MINUTES, -1), Moment(Window.NONE, MINUTES), False, id="older-than-the-absolute-cap"
        ),
    ],
)
def test_an_account_holds_a_live_session_exactly_when_the_session_gate_admits_the_session(
    migrated_database: ScratchDatabase,
    engine: Engine,
    build_directory: Path,
    issuer: FakeIssuer,
    created: Moment,
    expires: Moment,
    live: bool,
) -> None:
    seed_account(migrated_database, SUBJECT)

    def read_and_ask(app: FastAPI) -> None:
        config = installed_web_auth_config(app)
        now = datetime.fromtimestamp(config.wall_clock(), UTC)
        lifetime = config.session_lifetime
        opened = signed_in_session(PostgresSignIn(engine, LoggingAuditSink()).sign_in_transaction, config, SUBJECT)
        with migrated_database.connect() as connection:
            connection.execute(
                "UPDATE sessions SET created_at = %s, expires_at = %s WHERE id_hash = %s",
                [
                    now + created.offset_from_now(lifetime),
                    now + expires.offset_from_now(lifetime),
                    stored_key(opened.session_id),
                ],
            )
        counted = SUBJECT in accounts_with_a_live_session(engine, now, lifetime)
        with TestClient(app, base_url=PUBLIC_ORIGIN, follow_redirects=False, cookies=dict(opened.cookies)) as client:
            admitted = client.get(ACCOUNT_PATH).status_code == HTTPStatus.OK

        assert (counted, admitted) == (live, live)

    serve_and_run(build_directory, issuer, read_and_ask)
