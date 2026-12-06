from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI
from webauth.page_shell import PageBuildError

from board.host.main import main, serve, server_config
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket, free_port

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures("logging_restored")

COMMANDS = [pytest.param("serve", id="serve"), pytest.param("migrate", id="migrate")]


def refusal_of(command: str, build_directory: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    with pytest.raises(SystemExit) as refusal:
        main([command], build_directory=build_directory)
    assert refusal.value.code == 1
    return capsys.readouterr().err.splitlines()


def test_unset_database_settings_end_the_start_with_a_line_for_each(
    build_directory: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("BOARD_DATABASE_URL", raising=False)
    monkeypatch.delenv("BOARD_DATABASE_PASSWORD_FILE", raising=False)

    lines = refusal_of("serve", build_directory, capsys)

    assert lines == ["BOARD_DATABASE_URL is missing", "BOARD_DATABASE_PASSWORD_FILE is missing"]


def test_unset_sign_in_settings_end_the_start_with_a_line_for_each(
    unreachable_database_url: str, build_directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = refusal_of("serve", build_directory, capsys)

    assert lines == [
        "BOARD_OIDC_ISSUER is missing",
        "BOARD_PUBLIC_ORIGIN is missing",
        "BOARD_TRUSTED_PROXIES is missing",
        "BOARD_SESSION_SECRET_FILE is missing",
        "BOARD_OIDC_CLIENT_SECRET_FILE is missing",
        "REALM_CLIENT_ID is missing",
        "REALM_LOGIN_GROUP is missing",
        "REALM_ADMIN_GROUP is missing",
        "REALM_MCP_GROUP is missing",
        "REALM_MCP_SCOPE is missing",
        "REALM_AGENT_GROUP is missing",
        "REALM_MCP_CLIENT_ID is missing",
        "BOARD_REDIS_URL is missing",
    ]


@pytest.mark.usefixtures("sign_in_settings")
def test_unset_realm_names_end_the_start_with_a_line_for_each(
    unreachable_database_url: str,
    build_directory: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    names = ("REALM_CLIENT_ID", "REALM_ADMIN_GROUP", "REALM_MCP_SCOPE", "REALM_AGENT_GROUP")
    for name in names:
        monkeypatch.delenv(name)

    lines = refusal_of("serve", build_directory, capsys)

    assert lines == [f"{name} is missing" for name in names]


@pytest.mark.usefixtures("sign_in_settings")
def test_a_password_file_that_cannot_be_read_ends_the_start_naming_the_setting(
    unreachable_database_url: str,
    build_directory: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BOARD_DATABASE_PASSWORD_FILE", str(tmp_path / "no-password"))

    lines = refusal_of("serve", build_directory, capsys)

    assert lines == ["BOARD_DATABASE_PASSWORD_FILE names a file that cannot be read"]


@pytest.mark.usefixtures("sign_in_settings")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_database_that_does_not_answer_ends_the_start_naming_the_setting_and_never_the_address(
    command: str, unreachable_database_url: str, build_directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = refusal_of(command, build_directory, capsys)

    assert lines == [
        "the database does not answer or refuses the login; check BOARD_DATABASE_URL and BOARD_DATABASE_PASSWORD_FILE"
    ]


@pytest.mark.usefixtures("sign_in_settings")
def test_serve_refuses_to_start_without_a_page_build(unreachable_database_url: str, tmp_path: Path) -> None:
    with pytest.raises(PageBuildError):
        main(["serve"], build_directory=tmp_path)


def test_the_server_leaves_the_client_address_to_webauths_trusted_proxies() -> None:
    assert server_config(FastAPI(), host=LOOPBACK_HOST, port=free_port()).proxy_headers is False


def test_serve_ends_with_a_failure_when_its_port_is_taken() -> None:
    # A thread of its own, because a sync Playwright run on this worker leaves an event loop running on the main one.
    with bound_loopback_socket() as taken, ThreadPoolExecutor(max_workers=1) as thread:
        serving = thread.submit(serve, FastAPI(), host=LOOPBACK_HOST, port=taken.getsockname()[1])

        with pytest.raises(SystemExit) as ended:
            serving.result()

    assert ended.value.code != 0
