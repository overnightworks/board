"""A sign-in that cannot be built ends the start in one line that names the setting and never a value."""

import dataclasses
from typing import TYPE_CHECKING

import pytest
from webauth.admission import AdmissionConfig
from webauth.config import WebAuthConfig, WebAuthSettingError
from webauth.middleware.bearer_gate import ProtectedResource
from webauth.oidc import OidcClientConfig
from webauth.policies import AuthorizedParties

from board.config.secret_files import StartRefusedError
from board.config.settings import (
    ADMIN_GROUP_SETTING,
    LOGIN_GROUP_SETTING,
    OIDC_CLIENT_SECRET_FILE_SETTING,
    OIDC_ISSUER_SETTING,
    PUBLIC_ORIGIN_SETTING,
    SESSION_SECRET_FILE_SETTING,
)
from board.host import sign_in
from board.host.sign_in import SETTING_OF_REFUSED_FIELD, build_sign_in
from board.web.pages import load_pages
from tests.support.sign_in import SENTINEL, sign_in_configuration, single_process_stores

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from webauth.testing import FakeIssuer

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("sign_in_settings")]


def refusal_of(build_directory: Path, issuer: FakeIssuer) -> str:
    return str(refusal_error_of(build_directory, issuer))


def refusal_error_of(build_directory: Path, issuer: FakeIssuer) -> StartRefusedError:
    with pytest.raises(StartRefusedError) as refusal:
        build_sign_in(
            sign_in_configuration(issuer),
            pages=load_pages(build_directory),
            stores=single_process_stores(),
        )
    return refusal.value


def a_missing_file(directory: Path) -> Path:
    return directory / "no-secret"


def a_directory(directory: Path) -> Path:
    return directory


def an_empty_file(directory: Path) -> Path:
    file = directory / "empty"
    file.write_text("\n")
    return file


@pytest.mark.parametrize("setting", [SESSION_SECRET_FILE_SETTING, OIDC_CLIENT_SECRET_FILE_SETTING])
@pytest.mark.parametrize(
    ("secret_file", "cause"),
    [
        pytest.param(a_missing_file, "names a file that cannot be read", id="missing"),
        pytest.param(a_directory, "names a file that cannot be read", id="unreadable"),
        pytest.param(an_empty_file, "names an empty file", id="empty"),
    ],
)
def test_a_secret_file_that_is_missing_unreadable_or_empty_ends_the_start_naming_the_setting(
    build_directory: Path,
    issuer: FakeIssuer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    secret_file: Callable[[Path], Path],
    cause: str,
) -> None:
    monkeypatch.setenv(setting, str(secret_file(tmp_path)))

    assert refusal_of(build_directory, issuer) == f"{setting} {cause}"


def test_a_session_secret_that_is_too_short_ends_the_start_without_repeating_it(
    build_directory: Path, issuer: FakeIssuer, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    short_secret = tmp_path / "short-secret"
    short_secret.write_text(SENTINEL)
    monkeypatch.setenv(SESSION_SECRET_FILE_SETTING, str(short_secret))

    refusal = refusal_of(build_directory, issuer)

    assert refusal.startswith(f"{SESSION_SECRET_FILE_SETTING} is refused")
    assert SENTINEL not in refusal


DISCOVERY_FAILED = f"{OIDC_ISSUER_SETTING} names an issuer whose discovery failed: "


def test_an_issuer_that_does_not_answer_ends_the_start_naming_the_issuer_setting(
    build_directory: Path, issuer: FakeIssuer
) -> None:
    issuer.provider_metadata_down = True

    assert refusal_of(build_directory, issuer).startswith(DISCOVERY_FAILED)


def test_a_document_of_another_issuer_ends_the_start_without_repeating_the_address(
    build_directory: Path, issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(OIDC_ISSUER_SETTING, "https://elsewhere.example/realms/board")

    refusal = refusal_of(build_directory, issuer)

    assert refusal.startswith(DISCOVERY_FAILED)
    assert "elsewhere" not in refusal


@pytest.mark.parametrize(
    ("setting", "value", "forbidden"),
    [
        pytest.param(
            OIDC_ISSUER_SETTING, "http://issuer.example/realms/board", "issuer.example", id="issuer-over-http"
        ),
        pytest.param(PUBLIC_ORIGIN_SETTING, "http://board.example", "board.example", id="origin-over-http"),
    ],
)
def test_an_address_webauth_refuses_ends_the_start_naming_the_setting_at_fault_without_the_value(
    build_directory: Path,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
    setting: str,
    value: str,
    forbidden: str,
) -> None:
    monkeypatch.setenv(setting, value)

    refusal = refusal_of(build_directory, issuer)

    assert refusal.startswith(f"{setting} is refused: ")
    assert forbidden not in refusal


def test_an_admin_group_that_does_not_lie_below_the_login_group_ends_the_start_naming_both_settings(
    build_directory: Path, issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ADMIN_GROUP_SETTING, "/apps/other")

    refusal = refusal_error_of(build_directory, issuer)

    webauth_refusal = refusal.__context__
    assert isinstance(webauth_refusal, WebAuthSettingError)
    assert str(refusal) == f"{ADMIN_GROUP_SETTING} is refused: {webauth_refusal.rule} {LOGIN_GROUP_SETTING}"
    assert webauth_refusal.field not in str(refusal)
    assert isinstance(webauth_refusal.peer, str)
    assert webauth_refusal.peer not in str(refusal)


def test_every_field_the_map_blames_on_a_setting_is_a_field_of_webauths_config() -> None:
    webauth_fields = {
        field.name
        for config in (OidcClientConfig, WebAuthConfig, AdmissionConfig, ProtectedResource, AuthorizedParties)
        for field in dataclasses.fields(config)
    }

    # A dotted field is a parameter path of the people routes' install, whose last segment names the config's field.
    assert {field.rpartition(".")[2] for field in SETTING_OF_REFUSED_FIELD} <= webauth_fields


@pytest.mark.parametrize(
    ("refused_environment", "lacking"),
    [
        pytest.param(
            {PUBLIC_ORIGIN_SETTING: "http://board.example"},
            set(SETTING_OF_REFUSED_FIELD),
            id="the-refused-field-is-lacking",
        ),
        pytest.param(
            {ADMIN_GROUP_SETTING: "/apps/other"},
            {"login_group"},
            id="only-the-peer-of-the-refused-field-is-lacking",
        ),
    ],
)
def test_a_refused_field_or_peer_the_map_lacks_ends_the_start_as_boards_own_defect(
    build_directory: Path,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
    refused_environment: dict[str, str],
    lacking: set[str],
) -> None:
    monkeypatch.setattr(
        sign_in,
        "SETTING_OF_REFUSED_FIELD",
        {field: setting for field, setting in SETTING_OF_REFUSED_FIELD.items() if field not in lacking},
    )
    for name, value in refused_environment.items():
        monkeypatch.setenv(name, value)

    with pytest.raises(WebAuthSettingError):
        build_sign_in(
            sign_in_configuration(issuer),
            pages=load_pages(build_directory),
            stores=single_process_stores(),
        )
