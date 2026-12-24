import json
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import pytest
from agents.member import STANDING_URI
from fastapi import FastAPI
from fastapi.testclient import TestClient

from board.config.settings import (
    CREDENTIALS_FILE_SETTING,
    DATABASE_PASSWORD_FILE_SETTING,
    DATABASE_URL_SETTING,
    DEFAULT_LISTEN_HOST,
    HOST_SETTING,
)
from board.host.main import DEFAULT_PORT, main
from board.store.object_store import s3_object_store
from board.store.schema import metadata
from tests.support.calling import everyone_agrees
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket, free_port
from tests.support.mcp import AGENT_SUBJECT, LISTENER, listening_on, resource_token
from tests.support.migrations import upgrade_database
from tests.support.people import seed_account
from tests.support.serve import serve_and_run
from tests.support.served_board import started_board
from tests.support.settings import BUCKET_SETTING, ENDPOINT_SETTING, REGION_SETTING
from tests.support.sign_in import outside_arguments
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from pathlib import Path

    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


class ServerRecord:
    """A server that does not run: it keeps what the command handed it, and asks the app's `/health` once."""

    def __init__(self) -> None:
        self.app: FastAPI | None = None
        self.options: dict[str, Any] = {}
        self.health: HTTPStatus | None = None

    def __call__(self, app: FastAPI, **options: Any) -> None:
        self.app = app
        self.options = options
        self.health = HTTPStatus(TestClient(app, follow_redirects=False).get("/health").status_code)


@pytest.mark.parametrize(
    ("setting", "arguments", "expected"),
    [
        pytest.param(None, [], {"host": DEFAULT_LISTEN_HOST, "port": DEFAULT_PORT}, id="the-default-address"),
        pytest.param("192.0.2.2", [], {"host": "192.0.2.2", "port": DEFAULT_PORT}, id="the-setting-names-the-host"),
        pytest.param(
            "192.0.2.2", ["--host", "192.0.2.1", "--port", "9000"], {"host": "192.0.2.1", "port": 9000}, id="as-asked"
        ),
    ],
)
def test_serve_listens_where_it_is_asked_to_and_is_ready(
    monkeypatch: pytest.MonkeyPatch,
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    setting: str | None,
    arguments: list[str],
    expected: dict[str, Any],
) -> None:
    if setting is None:
        monkeypatch.delenv(HOST_SETTING, raising=False)
    else:
        monkeypatch.setenv(HOST_SETTING, setting)
    server = ServerRecord()

    main(["serve", *arguments], run_server=server, build_directory=build_directory, **outside_arguments(issuer))

    assert server.options == expected
    assert server.health == HTTPStatus.OK
    assert isinstance(server.app, FastAPI)


def test_serve_refuses_an_unmigrated_database_in_one_line_naming_the_command(
    empty_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    server = ServerRecord()
    arguments = outside_arguments(issuer)

    with pytest.raises(SystemExit) as refusal:
        main(["serve"], run_server=server, build_directory=build_directory, **arguments)

    assert refusal.value.code == 1
    assert capsys.readouterr().err.splitlines() == ["the database is not at this image's schema; run board migrate"]
    assert server.app is None


def test_a_database_one_revision_before_the_floor_s_is_refused_until_migrate_lifts_it_with_its_rows(
    empty_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    upgrade_database("0006")
    seed_account(empty_database, "subject", sessions=1)

    with pytest.raises(SystemExit):
        serve_and_run(build_directory, issuer, lambda _app: None)
    refused = capsys.readouterr().err.splitlines()
    main(["migrate"])
    served: list[FastAPI] = []
    serve_and_run(build_directory, issuer, served.append)

    assert refused == ["the database is not at this image's schema; run board migrate"]
    assert len(served) == 1
    assert empty_database.rows("SELECT account_id FROM sessions") == [("subject",)]


def test_a_wrong_password_ends_the_start_without_naming_it(
    empty_database: ScratchDatabase,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wrong_password = tmp_path / "wrong-password"
    wrong_password.write_text("not-the-password\n")
    monkeypatch.setenv(DATABASE_PASSWORD_FILE_SETTING, str(wrong_password))

    with pytest.raises(SystemExit) as refusal:
        main(["migrate"])

    assert refusal.value.code == 1
    output = capsys.readouterr()
    assert output.err.splitlines() == [
        "the database does not answer or refuses the login; "
        f"check {DATABASE_URL_SETTING} and {DATABASE_PASSWORD_FILE_SETTING}"
    ]
    assert empty_database.password not in output.out + output.err


def test_migrate_brings_an_empty_database_to_head_and_changes_nothing_on_a_second_run(
    empty_database: ScratchDatabase,
) -> None:
    main(["migrate"])
    tables_after_the_first = empty_database.tables()
    versions_after_the_first = empty_database.versions()

    main(["migrate"])

    assert set(tables_after_the_first) == {*metadata.tables, "alembic_version"}
    assert empty_database.tables() == tables_after_the_first
    assert empty_database.versions() == versions_after_the_first


def test_migrate_needs_none_of_the_bucket_settings(
    empty_database: ScratchDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (BUCKET_SETTING, ENDPOINT_SETTING, REGION_SETTING, CREDENTIALS_FILE_SETTING):
        monkeypatch.delenv(name, raising=False)

    main(["migrate"])

    assert set(empty_database.tables()) == {*metadata.tables, "alembic_version"}


def test_a_bucket_that_is_down_stops_no_start_and_changes_neither_health_path(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENDPOINT_SETTING, f"http://{LOOPBACK_HOST}:{free_port()}")
    answered: list[int] = []

    def ask_the_app(app: FastAPI) -> None:
        with TestClient(app) as client:
            answered.extend(client.get(path).status_code for path in ("/health", "/health/live"))

    serve_and_run(build_directory, issuer, ask_the_app, object_store=s3_object_store)

    assert answered == [HTTPStatus.OK, HTTPStatus.OK]


def test_a_migrate_a_serve_and_a_health_call_leave_no_engine_line_even_at_debug(
    empty_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOG_LEVEL", "debug")

    main(["migrate"])
    main(["serve"], run_server=ServerRecord(), build_directory=build_directory, **outside_arguments(issuer))

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line for line in lines if line.get("logger", "").startswith("sqlalchemy.engine")] == []
    assert lines != []


def test_the_served_app_sweeps_the_expired_sessions_when_it_starts(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    now = datetime.now(UTC)
    seed_account(
        migrated_database,
        "subject",
        sessions=1,
        created_at=now - timedelta(days=2),
        expires_at=now - timedelta(days=1),
    )

    def run_the_app(app: FastAPI) -> None:
        with TestClient(app):
            wait_for(lambda: not migrated_database.rows("SELECT id_hash FROM sessions"))

    serve_and_run(build_directory, issuer, run_the_app)


def test_a_stop_completes_an_agents_open_listen_and_ends_the_servers_run(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    with bound_loopback_socket() as listener:
        outside = {"build_directory": build_directory, **everyone_agrees(LISTENER)}
        board = started_board(migrated_database.environment, listener, issuer, outside)
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        try:
            with listening_on(listener.getsockname()[1], token, STANDING_URI) as listen:
                board.stop()

                assert not board.is_alive(), "the server's run waits for the open listen"
                completion = listen.completion()
        finally:
            board.stop()

    assert completion["result"]["resultType"] == "complete"
    assert board.failure is None
