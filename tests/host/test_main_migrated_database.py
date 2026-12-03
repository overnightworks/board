import json
import time
from http import HTTPStatus
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from board.host.main import DEFAULT_HOST, DEFAULT_PORT, main
from tests.support.sign_in import issuer_arguments

if TYPE_CHECKING:
    from pathlib import Path

    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

UNKNOWN_REVISION = "feedfacecafe"
SWEEP_WAIT_SECONDS = 20
SWEEP_POLL_SECONDS = 0.05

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
    ("arguments", "expected"),
    [
        pytest.param([], {"host": DEFAULT_HOST, "port": DEFAULT_PORT}, id="the-default-address"),
        pytest.param(["--host", "192.0.2.1", "--port", "9000"], {"host": "192.0.2.1", "port": 9000}, id="as-asked"),
    ],
)
def test_serve_listens_where_it_is_asked_to_and_is_ready(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    arguments: list[str],
    expected: dict[str, Any],
) -> None:
    server = ServerRecord()

    main(["serve", *arguments], run_server=server, build_directory=build_directory, **issuer_arguments(issuer))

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
    arguments = issuer_arguments(issuer)

    with pytest.raises(SystemExit) as refusal:
        main(["serve"], run_server=server, build_directory=build_directory, **arguments)

    assert refusal.value.code == 1
    assert capsys.readouterr().err.splitlines() == ["the database is not at this image's schema; run board migrate"]
    assert server.app is None


def test_a_wrong_password_ends_the_start_without_naming_it(
    empty_database: ScratchDatabase,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    wrong_password = tmp_path / "wrong-password"
    wrong_password.write_text("not-the-password\n")
    monkeypatch.setenv("BOARD_DATABASE_PASSWORD_FILE", str(wrong_password))

    with pytest.raises(SystemExit) as refusal:
        main(["migrate"])

    assert refusal.value.code == 1
    output = capsys.readouterr()
    assert output.err.splitlines() == [
        "the database does not answer or refuses the login; check BOARD_DATABASE_URL and BOARD_DATABASE_PASSWORD_FILE"
    ]
    assert empty_database.password not in output.out + output.err


def test_migrate_refuses_a_schema_this_image_does_not_know_and_leaves_the_database_as_it_is(
    migrated_database: ScratchDatabase, capsys: pytest.CaptureFixture[str]
) -> None:
    with migrated_database.connect() as connection:
        connection.execute("UPDATE alembic_version SET version_num = %s", [UNKNOWN_REVISION])
    tables_before = migrated_database.tables()
    capsys.readouterr()

    with pytest.raises(SystemExit) as refusal:
        main(["migrate"])

    assert refusal.value.code == 1
    output = capsys.readouterr()
    assert output.err.splitlines() == [
        "the database is at a schema this image does not know; a newer image migrated it"
    ]
    assert migrated_database.password not in output.out + output.err
    assert migrated_database.versions() == [UNKNOWN_REVISION]
    assert migrated_database.tables() == tables_before


def test_migrate_brings_an_empty_database_to_head_and_changes_nothing_on_a_second_run(
    empty_database: ScratchDatabase,
) -> None:
    main(["migrate"])
    tables_after_the_first = empty_database.tables()
    versions_after_the_first = empty_database.versions()

    main(["migrate"])

    assert tables_after_the_first == ["accounts", "alembic_version", "sessions"]
    assert empty_database.tables() == tables_after_the_first
    assert empty_database.versions() == versions_after_the_first


def test_a_migrate_a_serve_and_a_health_call_leave_no_engine_line_even_at_debug(
    empty_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LOG_LEVEL", "debug")

    main(["migrate"])
    main(["serve"], run_server=ServerRecord(), build_directory=build_directory, **issuer_arguments(issuer))

    lines = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [line for line in lines if line.get("logger", "").startswith("sqlalchemy.engine")] == []
    assert lines != []


def test_the_served_app_sweeps_the_expired_sessions_when_it_starts(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    with migrated_database.connect() as connection:
        connection.execute(
            "INSERT INTO accounts (id, username, role, kind) VALUES ('subject', 'anna', 'user', 'person')"
        )
        connection.execute(
            "INSERT INTO sessions (id_hash, account_id, created_at, expires_at)"
            " VALUES ('ended', 'subject', now() - interval '2 days', now() - interval '1 day')"
        )
    remaining: list[object] = []

    def run_the_app(app: FastAPI, **_options: Any) -> None:
        with TestClient(app):
            deadline = time.monotonic() + SWEEP_WAIT_SECONDS
            while time.monotonic() < deadline:
                remaining[:] = migrated_database.rows("SELECT id_hash FROM sessions")
                if not remaining:
                    return
                time.sleep(SWEEP_POLL_SECONDS)

    main(["serve"], run_server=run_the_app, build_directory=build_directory, **issuer_arguments(issuer))

    assert remaining == []
