import re
from ipaddress import IPv4Address
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from webauth.proxies import TrustedProxies

from board.config.secret_files import StartRefusedError
from board.config.settings import (
    ADMIN_GROUP_SETTING,
    AWS_PREFIX,
    CLIENT_ID_SETTING,
    CREDENTIALS_FILE_SETTING,
    DATABASE_PASSWORD_FILE_SETTING,
    DATABASE_URL_SETTING,
    DEFAULT_LISTEN_HOST,
    HOST_SETTING,
    LOGIN_GROUP_SETTING,
    MCP_CLIENT_ID_SETTING,
    MCP_SCOPE_SETTING,
    OIDC_CLIENT_SECRET_FILE_SETTING,
    OIDC_ISSUER_SETTING,
    PUBLIC_ORIGIN_SETTING,
    REALM_PREFIX,
    REDIS_URL_SETTING,
    SESSION_SECRET_FILE_SETTING,
    AwsSettings,
    BucketSettings,
    DatabaseSettings,
    ListenSettings,
    RealmSettings,
    RedisSettings,
    RedisUrlRule,
    SharingListSettings,
    SignInSettings,
    read_aws_settings,
    read_bucket_settings,
    read_database_settings,
    read_listen_settings,
    read_realm_settings,
    read_redis_settings,
    read_sharing_list_settings,
    read_sign_in_settings,
    setting_name,
)
from tests.support.settings import (
    BUCKET_SETTING,
    ENDPOINT_SETTING,
    REGION_SETTING,
    SHARING_LIST_SETTING,
    required_setting_names,
)
from tests.support.sign_in import (
    ADMIN_GROUP,
    AGENT_GROUP,
    CLIENT_ID,
    LOGIN_GROUP,
    MCP_CLIENT_ID,
    MCP_GROUP,
    MCP_SCOPE,
    PUBLIC_ORIGIN,
    REDIS_URL,
    SENTINEL,
)

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.integration

README = Path(__file__).parents[2] / "README.md"
URL = "postgresql://board@database.example:5432/board"
TRUSTED_PROXIES_SETTING = setting_name("trusted_proxies")


@pytest.fixture
def password_file(tmp_path: Path) -> Path:
    file = tmp_path / "database-password"
    file.write_text(f"{SENTINEL}\n")
    return file


@pytest.fixture
def database_environment(monkeypatch: pytest.MonkeyPatch, password_file: Path) -> None:
    monkeypatch.setenv(DATABASE_URL_SETTING, URL)
    monkeypatch.setenv(DATABASE_PASSWORD_FILE_SETTING, str(password_file))


@pytest.mark.usefixtures("database_environment")
def test_the_settings_name_the_database_and_the_file_that_holds_its_password(password_file: Path) -> None:
    settings = read_database_settings()

    assert settings.database_url == URL
    assert settings.database_password_file == password_file


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        pytest.param(
            DATABASE_URL_SETTING, f"postgresql://board:{SENTINEL}@database.example/board", id="with-a-password"
        ),
        pytest.param(DATABASE_URL_SETTING, "postgresql://board:@database.example/board", id="with-an-empty-password"),
        pytest.param(
            DATABASE_URL_SETTING,
            "postgresql://board@database.example/board?host=elsewhere.example",
            id="with-a-query-parameter",
        ),
        pytest.param(DATABASE_URL_SETTING, "postgresql://board@database.example/board?", id="with-an-empty-query"),
        pytest.param(
            DATABASE_URL_SETTING,
            "postgresql://board@database.example/board#?host=elsewhere.example",
            id="with-a-query-in-a-fragment",
        ),
        pytest.param(DATABASE_URL_SETTING, "postgresql+psycopg://board@database.example/board", id="with-a-driver"),
        pytest.param(DATABASE_URL_SETTING, "mysql://board@database.example/board", id="of-another-database"),
        pytest.param(DATABASE_URL_SETTING, "postgresql://database.example/board", id="without-a-user"),
        pytest.param(DATABASE_URL_SETTING, "postgresql://board@/board", id="without-a-host"),
        pytest.param(DATABASE_URL_SETTING, "postgresql://board@database.example", id="without-a-database"),
        pytest.param(
            DATABASE_URL_SETTING, "postgresql://board@database.example:port/board", id="with-a-port-that-is-no-number"
        ),
        pytest.param(DATABASE_URL_SETTING, "postgresql://board@database.example:/board", id="with-an-empty-port"),
        pytest.param(DATABASE_URL_SETTING, SENTINEL, id="no-url"),
        pytest.param(DATABASE_PASSWORD_FILE_SETTING, f"{SENTINEL}/password", id="a-relative-password-file"),
    ],
)
def test_a_malformed_setting_refuses_the_start_naming_it(
    monkeypatch: pytest.MonkeyPatch, database_environment: None, setting: str, value: str
) -> None:
    monkeypatch.setenv(setting, value)

    with pytest.raises(StartRefusedError) as refusal:
        read_database_settings()

    assert str(refusal.value) == f"{setting} is malformed"


@pytest.mark.parametrize("setting", [DATABASE_URL_SETTING, DATABASE_PASSWORD_FILE_SETTING])
def test_a_missing_setting_refuses_the_start_naming_it(
    monkeypatch: pytest.MonkeyPatch, database_environment: None, setting: str
) -> None:
    monkeypatch.delenv(setting)

    with pytest.raises(StartRefusedError) as refusal:
        read_database_settings()

    assert str(refusal.value) == f"{setting} is missing"


def test_every_refused_setting_has_a_line_of_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(DATABASE_URL_SETTING, f"postgresql://board:{SENTINEL}@database.example/board")
    monkeypatch.delenv(DATABASE_PASSWORD_FILE_SETTING, raising=False)

    with pytest.raises(StartRefusedError) as refusal:
        read_database_settings()

    assert str(refusal.value).splitlines() == [
        f"{DATABASE_URL_SETTING} is malformed",
        f"{DATABASE_PASSWORD_FILE_SETTING} is missing",
    ]


def test_the_settings_show_neither_the_url_nor_the_password_file(database_environment: None) -> None:
    settings = read_database_settings()

    assert URL not in repr(settings)
    assert "database-password" not in repr(settings)


def test_the_listen_host_is_loopback_without_a_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(HOST_SETTING, raising=False)

    assert read_listen_settings().host == DEFAULT_LISTEN_HOST


@pytest.mark.parametrize("host", [str(IPv4Address(0)), "::1", "192.0.2.7", "localhost", "board.example"])
def test_the_listen_host_is_the_ip_address_or_host_name_the_setting_names(
    monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    monkeypatch.setenv(HOST_SETTING, host)

    assert read_listen_settings().host == host


@pytest.mark.parametrize(
    "host",
    [
        pytest.param("", id="empty"),
        pytest.param("http://localhost", id="a-url"),
        pytest.param("host:8080", id="with-a-port"),
        pytest.param("-board.example", id="a-label-with-a-leading-hyphen"),
        pytest.param("board..example", id="an-empty-label"),
        pytest.param("a" * 64, id="a-label-over-63-characters"),
        pytest.param(".".join(["abcdefghi"] * 26), id="a-name-over-253-characters"),
    ],
)
def test_a_malformed_listen_host_refuses_the_start_naming_it(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    monkeypatch.setenv(HOST_SETTING, host)

    with pytest.raises(StartRefusedError) as refusal:
        read_listen_settings()

    assert str(refusal.value) == f"{HOST_SETTING} is malformed"


def test_the_sign_in_settings_name_the_issuer_the_origin_the_proxies_and_the_secret_files(
    sign_in_settings: dict[str, str],
) -> None:
    settings = read_sign_in_settings()

    assert settings.oidc_issuer == sign_in_settings[OIDC_ISSUER_SETTING]
    assert settings.public_origin == PUBLIC_ORIGIN
    assert settings.trusted_proxies == TrustedProxies.parse(sign_in_settings[TRUSTED_PROXIES_SETTING])
    assert settings.session_secret_file == Path(sign_in_settings[SESSION_SECRET_FILE_SETTING])
    assert settings.oidc_client_secret_file == Path(sign_in_settings[OIDC_CLIENT_SECRET_FILE_SETTING])


@pytest.mark.usefixtures("sign_in_settings")
def test_the_realm_names_are_the_client_the_groups_and_what_the_mcp_endpoint_admits() -> None:
    realm = read_realm_settings()

    assert (realm.client_id, str(realm.login_group), str(realm.admin_group)) == (CLIENT_ID, LOGIN_GROUP, ADMIN_GROUP)
    assert (str(realm.mcp_group), realm.mcp_scope, str(realm.agent_group), realm.mcp_client_id) == (
        MCP_GROUP,
        MCP_SCOPE,
        AGENT_GROUP,
        MCP_CLIENT_ID,
    )


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        pytest.param(PUBLIC_ORIGIN_SETTING, f"{PUBLIC_ORIGIN}/path", id="an-origin-with-a-path"),
        pytest.param(PUBLIC_ORIGIN_SETTING, "ftp://board.test", id="an-origin-of-another-scheme"),
        pytest.param(PUBLIC_ORIGIN_SETTING, SENTINEL, id="no-origin"),
        pytest.param(TRUSTED_PROXIES_SETTING, SENTINEL, id="proxies-that-name-no-address"),
        pytest.param(SESSION_SECRET_FILE_SETTING, f"{SENTINEL}/secret", id="a-relative-session-secret-path"),
        pytest.param(OIDC_CLIENT_SECRET_FILE_SETTING, f"{SENTINEL}/secret", id="a-relative-client-secret-path"),
    ],
)
@pytest.mark.usefixtures("sign_in_settings")
def test_a_malformed_sign_in_setting_refuses_the_start_naming_it(
    monkeypatch: pytest.MonkeyPatch, setting: str, value: str
) -> None:
    monkeypatch.setenv(setting, value)

    with pytest.raises(StartRefusedError) as refusal:
        read_sign_in_settings()

    assert str(refusal.value) == f"{setting} is malformed"


@pytest.mark.parametrize(
    ("setting", "value"),
    [
        pytest.param(LOGIN_GROUP_SETTING, SENTINEL, id="a-login-group-that-is-no-path"),
        pytest.param(ADMIN_GROUP_SETTING, "/apps/board/", id="an-admin-group-with-an-empty-segment"),
        pytest.param(setting_name("mcp_group", REALM_PREFIX), SENTINEL, id="an-mcp-group-that-is-no-path"),
        pytest.param(setting_name("agent_group", REALM_PREFIX), SENTINEL, id="an-agent-group-that-is-no-path"),
    ],
)
@pytest.mark.usefixtures("sign_in_settings")
def test_a_malformed_realm_name_refuses_the_start_naming_it(
    monkeypatch: pytest.MonkeyPatch, setting: str, value: str
) -> None:
    monkeypatch.setenv(setting, value)

    with pytest.raises(StartRefusedError) as refusal:
        read_realm_settings()

    assert str(refusal.value) == f"{setting} is malformed"


OUTSIDE_SETTINGS = [
    pytest.param(read_bucket_settings, BUCKET_SETTING, id=BUCKET_SETTING),
    *(
        pytest.param(read_aws_settings, name, id=name)
        for name in (ENDPOINT_SETTING, REGION_SETTING, CREDENTIALS_FILE_SETTING)
    ),
    pytest.param(read_sharing_list_settings, SHARING_LIST_SETTING, id=SHARING_LIST_SETTING),
]


@pytest.mark.parametrize(
    ("read", "setting"),
    [pytest.param(read_realm_settings, CLIENT_ID_SETTING, id=CLIENT_ID_SETTING), *OUTSIDE_SETTINGS],
)
@pytest.mark.usefixtures("sign_in_settings")
def test_an_empty_setting_counts_as_missing(
    monkeypatch: pytest.MonkeyPatch, read: Callable[[], object], setting: str
) -> None:
    monkeypatch.setenv(setting, "")

    with pytest.raises(StartRefusedError) as refusal:
        read()

    assert str(refusal.value) == f"{setting} is missing"


@pytest.mark.parametrize(
    "endpoint",
    [
        pytest.param("http://127.0.0.1:3900", id="an-address-and-a-port"),
        pytest.param("http://[::1]:3900", id="an-ipv6-address"),
        pytest.param("https://garage.objectstore.svc", id="a-name-without-a-port"),
    ],
)
@pytest.mark.usefixtures("sign_in_settings")
def test_an_endpoint_that_is_an_origin_is_taken(monkeypatch: pytest.MonkeyPatch, endpoint: str) -> None:
    monkeypatch.setenv(ENDPOINT_SETTING, endpoint)

    assert read_aws_settings().endpoint_url_s3 == endpoint


@pytest.mark.parametrize(
    ("read", "setting", "value"),
    [
        *(
            pytest.param(read_aws_settings, setting, value, id=case)
            for case, setting, value in (
                ("an-endpoint-with-a-trailing-slash", ENDPOINT_SETTING, f"http://{SENTINEL}/"),
                ("an-endpoint-of-another-scheme", ENDPOINT_SETTING, f"s3://{SENTINEL}"),
                ("an-endpoint-whose-host-holds-a-space", ENDPOINT_SETTING, f"http://{SENTINEL} x"),
                ("an-endpoint-whose-host-is-no-name", ENDPOINT_SETTING, f"http://{SENTINEL}_x:3900"),
                ("an-endpoint-without-a-host", ENDPOINT_SETTING, "http://:3900"),
                ("an-endpoint-with-a-user", ENDPOINT_SETTING, f"http://{SENTINEL}@objects:3900"),
                ("an-endpoint-with-a-port-that-is-no-number", ENDPOINT_SETTING, f"http://{SENTINEL}:port"),
                ("an-endpoint-with-a-port-out-of-range", ENDPOINT_SETTING, f"http://{SENTINEL}:99999"),
                ("an-endpoint-with-an-empty-port", ENDPOINT_SETTING, f"http://{SENTINEL}:"),
                ("an-endpoint-with-an-ipv6-zone", ENDPOINT_SETTING, f"http://[fe80::1%{SENTINEL}:1]:3900"),
                ("a-region-with-a-space", REGION_SETTING, f"{SENTINEL} x"),
                ("a-region-of-two-labels", REGION_SETTING, f"{SENTINEL}.x"),
                ("a-region-of-digits", REGION_SETTING, "12"),
                ("a-relative-credentials-path", CREDENTIALS_FILE_SETTING, f"{SENTINEL}/credentials"),
            )
        ),
        pytest.param(read_bucket_settings, BUCKET_SETTING, f"{SENTINEL} x", id="a-bucket-with-a-space"),
        pytest.param(read_bucket_settings, BUCKET_SETTING, f"{SENTINEL}/x", id="a-bucket-with-a-path"),
        *(
            pytest.param(read_sharing_list_settings, SHARING_LIST_SETTING, value, id=case)
            for case, value in (
                ("a-sharing-list-over-https", f"https://{SENTINEL}/sharing.json"),
                ("a-sharing-list-with-a-user", f"http://{SENTINEL}@people-sharing/sharing.json"),
                ("a-sharing-list-without-a-path", f"http://{SENTINEL}:8080"),
                ("a-sharing-list-with-a-query", f"http://people-sharing/sharing.json?{SENTINEL}"),
            )
        ),
    ],
)
@pytest.mark.usefixtures("sign_in_settings")
def test_a_malformed_outside_setting_refuses_the_start_naming_it(
    monkeypatch: pytest.MonkeyPatch, read: Callable[[], object], setting: str, value: str
) -> None:
    monkeypatch.setenv(setting, value)

    with pytest.raises(StartRefusedError) as refusal:
        read()

    assert str(refusal.value) == f"{setting} is malformed"


@pytest.mark.parametrize(
    ("read", "setting"),
    [
        *(
            pytest.param(read_sign_in_settings, name, id=name)
            for name in sorted(required_setting_names(SignInSettings))
        ),
        *(
            pytest.param(read_realm_settings, name, id=name)
            for name in sorted(required_setting_names(RealmSettings, REALM_PREFIX))
        ),
        pytest.param(read_redis_settings, REDIS_URL_SETTING, id=REDIS_URL_SETTING),
        *OUTSIDE_SETTINGS,
    ],
)
@pytest.mark.usefixtures("sign_in_settings")
def test_a_missing_serve_setting_refuses_the_start_naming_it(
    monkeypatch: pytest.MonkeyPatch, read: Callable[[], object], setting: str
) -> None:
    monkeypatch.delenv(setting)

    with pytest.raises(StartRefusedError) as refusal:
        read()

    assert str(refusal.value) == f"{setting} is missing"


@pytest.mark.parametrize(
    "url",
    [
        pytest.param(REDIS_URL, id="a-database-number-after-the-port"),
        pytest.param("redis://redis:6379", id="without-a-path"),
        pytest.param("rediss://redis.example:6380/3", id="over-tls-with-a-database-number"),
        pytest.param("redis://redis", id="without-a-port"),
        pytest.param(f"{REDIS_URL}\n", id="a-trailing-newline-from-a-secret-file"),
    ],
)
def test_a_redis_url_within_the_rules_is_taken(monkeypatch: pytest.MonkeyPatch, url: str) -> None:
    monkeypatch.setenv(REDIS_URL_SETTING, url)

    assert read_redis_settings().redis_url == url


@pytest.mark.parametrize(
    ("url", "rule"),
    [
        pytest.param(SENTINEL, RedisUrlRule.SCHEME, id="no-url"),
        pytest.param(f"http://{SENTINEL}:6379/0", RedisUrlRule.SCHEME, id="a-scheme-that-is-not-redis"),
        pytest.param(" redis://redis:6379/0", RedisUrlRule.SCHEME, id="a-leading-space"),
        pytest.param("\x01redis://redis:6379/0", RedisUrlRule.SCHEME, id="a-leading-control-character"),
        pytest.param("re\tdis://redis:6379/0", RedisUrlRule.SCHEME, id="a-tab-inside-the-scheme"),
        pytest.param("redis:foo", RedisUrlRule.SCHEME, id="a-scheme-without-slashes"),
        pytest.param(f"redis://[{SENTINEL}", RedisUrlRule.HOST, id="a-host-bracket-left-open"),
        pytest.param("redis:///0", RedisUrlRule.HOST, id="no-host"),
        pytest.param(f"redis://{SENTINEL}:port/0", RedisUrlRule.PORT, id="a-port-that-is-no-number"),
        pytest.param(f"redis://{SENTINEL}:/0", RedisUrlRule.PORT, id="an-empty-port"),
        pytest.param(f"redis://{SENTINEL}:99999/0", RedisUrlRule.PORT, id="a-port-out-of-range"),
        pytest.param(f"redis://{SENTINEL}@redis:6379/0", RedisUrlRule.CREDENTIALS, id="a-user"),
        pytest.param(f"redis://:{SENTINEL}@redis:6379/0", RedisUrlRule.CREDENTIALS, id="a-password"),
        pytest.param(f"redis://redis:6379/{SENTINEL}", RedisUrlRule.PATH, id="a-path-that-is-no-database-number"),
        pytest.param("redis://redis:6379/0/1", RedisUrlRule.PATH, id="a-path-of-two-segments"),
        pytest.param("redis://redis:6379/", RedisUrlRule.PATH, id="a-slash-without-a-database-number"),
        pytest.param(f"redis://redis:6379/0?{SENTINEL}=1", RedisUrlRule.QUERY_OR_FRAGMENT, id="a-query"),
        pytest.param("redis://redis:6379/0?", RedisUrlRule.QUERY_OR_FRAGMENT, id="an-empty-query"),
        pytest.param(f"redis://redis:6379/0#{SENTINEL}", RedisUrlRule.QUERY_OR_FRAGMENT, id="a-fragment"),
    ],
)
def test_a_redis_url_against_a_rule_refuses_the_start_naming_the_setting_and_the_rule(
    monkeypatch: pytest.MonkeyPatch, url: str, rule: RedisUrlRule
) -> None:
    monkeypatch.setenv(REDIS_URL_SETTING, url)

    with pytest.raises(StartRefusedError) as refusal:
        read_redis_settings()

    assert str(refusal.value) == f"{REDIS_URL_SETTING} is malformed: {rule}"


def test_the_sharing_list_is_read_at_the_address_the_setting_names(monkeypatch: pytest.MonkeyPatch) -> None:
    url = "http://people-sharing.keycloak.svc.cluster.local:8080/sharing.json"
    monkeypatch.setenv(SHARING_LIST_SETTING, url)

    assert read_sharing_list_settings().sharing_list_url.url == url


def every_setting() -> set[str]:
    return {
        *(
            setting_name(field)
            for field in (
                *DatabaseSettings.model_fields,
                *ListenSettings.model_fields,
                *SignInSettings.model_fields,
                *RedisSettings.model_fields,
                *BucketSettings.model_fields,
                *SharingListSettings.model_fields,
            )
        ),
        *(setting_name(field, REALM_PREFIX) for field in RealmSettings.model_fields),
        *(setting_name(field, AWS_PREFIX) for field in AwsSettings.model_fields),
    }


def test_the_readme_table_names_every_setting_and_only_them() -> None:
    section = README.read_text().partition("## Configuration")[2].partition("\n## ")[0]
    table_settings = set(re.findall(r"^\| `((?:BOARD|REALM|AWS)_[A-Z0-9_]+)` \|", section, flags=re.MULTILINE))

    assert table_settings == every_setting()


def test_every_setting_a_refusal_names_is_a_setting_of_a_settings_class() -> None:
    assert {
        DATABASE_URL_SETTING,
        DATABASE_PASSWORD_FILE_SETTING,
        HOST_SETTING,
        REDIS_URL_SETTING,
        OIDC_ISSUER_SETTING,
        PUBLIC_ORIGIN_SETTING,
        SESSION_SECRET_FILE_SETTING,
        OIDC_CLIENT_SECRET_FILE_SETTING,
        LOGIN_GROUP_SETTING,
        ADMIN_GROUP_SETTING,
        MCP_SCOPE_SETTING,
        MCP_CLIENT_ID_SETTING,
        BUCKET_SETTING,
        ENDPOINT_SETTING,
        REGION_SETTING,
        CREDENTIALS_FILE_SETTING,
    } <= every_setting()
