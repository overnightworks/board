from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI
from webauth.page_shell import PageBuildError

from board.config.secret_files import StartRefusedError
from board.config.settings import (
    AWS_PREFIX,
    CREDENTIALS_FILE_SETTING,
    DATABASE_PASSWORD_FILE_SETTING,
    DATABASE_URL_SETTING,
    ENVIRONMENT_PREFIX,
    HOST_SETTING,
    REALM_PREFIX,
    AwsSettings,
    BucketSettings,
    DatabaseSettings,
    RealmSettings,
    RedisSettings,
    SharingListSettings,
    SignInSettings,
    read_listen_settings,
)
from board.host.main import main, serve, server_config
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket, free_port
from tests.support.settings import BUCKET_SETTING, ENDPOINT_SETTING, REGION_SETTING, required_setting_names

if TYPE_CHECKING:
    from pathlib import Path

    from pydantic_settings import BaseSettings

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored")]

COMMANDS = [pytest.param("serve", id="serve"), pytest.param("migrate", id="migrate")]


def refusal_of(command: str, build_directory: Path, capsys: pytest.CaptureFixture[str]) -> list[str]:
    with pytest.raises(SystemExit) as refusal:
        main([command], build_directory=build_directory)
    assert refusal.value.code == 1
    return capsys.readouterr().err.splitlines()


def missing_lines(settings_class: type[BaseSettings], prefix: str = ENVIRONMENT_PREFIX) -> list[str]:
    """The refusal lines for a start that sets none of the required fields of `settings_class`."""
    return [f"{name} is missing" for name in required_setting_names(settings_class, prefix)]


def test_unset_database_settings_end_the_start_with_a_line_for_each(
    build_directory: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(DATABASE_URL_SETTING, raising=False)
    monkeypatch.delenv(DATABASE_PASSWORD_FILE_SETTING, raising=False)

    lines = refusal_of("serve", build_directory, capsys)

    assert lines == missing_lines(DatabaseSettings)


def test_unset_serve_settings_end_the_start_with_a_line_for_each(
    unreachable_database_url: str,
    build_directory: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The run that provides a bucket sets these.
    for name in (BUCKET_SETTING, ENDPOINT_SETTING, REGION_SETTING, CREDENTIALS_FILE_SETTING):
        monkeypatch.delenv(name, raising=False)

    lines = refusal_of("serve", build_directory, capsys)

    assert lines == [
        *missing_lines(SignInSettings),
        *missing_lines(RealmSettings, REALM_PREFIX),
        *missing_lines(RedisSettings),
        *missing_lines(BucketSettings),
        *missing_lines(AwsSettings, AWS_PREFIX),
        *missing_lines(SharingListSettings),
    ]


def test_a_malformed_listen_host_ends_the_start_with_the_settings_own_refusal(
    unreachable_database_url: str,
    build_directory: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(HOST_SETTING, "http://localhost")
    with pytest.raises(StartRefusedError) as settings_refusal:
        read_listen_settings()

    lines = refusal_of("serve", build_directory, capsys)

    assert lines == [str(settings_refusal.value)]


@pytest.mark.usefixtures("sign_in_settings")
def test_a_password_file_that_cannot_be_read_ends_the_start_naming_the_setting(
    unreachable_database_url: str,
    build_directory: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(DATABASE_PASSWORD_FILE_SETTING, str(tmp_path / "no-password"))

    lines = refusal_of("serve", build_directory, capsys)

    assert lines == [f"{DATABASE_PASSWORD_FILE_SETTING} names a file that cannot be read"]


@pytest.mark.usefixtures("sign_in_settings")
@pytest.mark.parametrize("command", COMMANDS)
def test_a_database_that_does_not_answer_ends_the_start_naming_the_setting_and_never_the_address(
    command: str, unreachable_database_url: str, build_directory: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    lines = refusal_of(command, build_directory, capsys)

    assert lines == [
        "the database does not answer or refuses the login;"
        f" check {DATABASE_URL_SETTING} and {DATABASE_PASSWORD_FILE_SETTING}"
    ]


@pytest.mark.parametrize(
    ("content", "refusal"),
    [
        pytest.param(None, "names a file that cannot be read", id="no-file"),
        pytest.param("", "names an empty file", id="an-empty-file"),
        pytest.param("aws_access_key_id = a\n", "names a file that holds no key", id="without-a-section"),
        pytest.param("[default]\naws_access_key_id = a\n", "names a file that holds no key", id="half-a-key"),
        pytest.param(
            "[default]\naws_access_key_id =\naws_secret_access_key =\n",
            "names a file that holds no key",
            id="a-key-with-no-values",
        ),
        pytest.param(
            "[default]\naws_access_key_id = a\naws_secret_access_key =\n",
            "names a file that holds no key",
            id="a-key-id-with-an-empty-secret",
        ),
        pytest.param(
            "[other]\naws_access_key_id = a\naws_secret_access_key = b\n",
            "names a file that holds no key",
            id="a-key-outside-the-default-section",
        ),
    ],
)
@pytest.mark.usefixtures("sign_in_settings")
def test_a_credentials_file_without_a_key_ends_the_start_naming_the_setting(
    unreachable_database_url: str,
    build_directory: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    content: str | None,
    refusal: str,
) -> None:
    credentials = tmp_path / "credentials"
    if content is not None:
        credentials.write_text(content)
    monkeypatch.setenv(CREDENTIALS_FILE_SETTING, str(credentials))
    # boto3 looks for a key elsewhere before it gives up; none of those places is this test's.
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.setenv("AWS_CONFIG_FILE", str(tmp_path / "no-config"))
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")

    lines = refusal_of("serve", build_directory, capsys)

    assert lines == [f"{CREDENTIALS_FILE_SETTING} {refusal}"]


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
