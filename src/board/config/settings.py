"""Board's settings, read from the environment; the database URL must name no password.
A secret arrives only as a file the setting names."""

import re
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, BeforeValidator, Field, ValidationError
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from webauth.admission import GroupPath
from webauth.proxies import TrustedProxies

from board.config.secret_files import StartRefusedError

ENVIRONMENT_PREFIX = "BOARD_"
# Loopback, so that a bare run on a workstation is not reachable from the network.
DEFAULT_LISTEN_HOST = "127.0.0.1"
# RFC 1123: dot-separated labels of letters, digits and inner hyphens, each at most 63 characters.
_HOST_NAME = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*")
_HOST_NAME_LIMIT = 253
# The platform hands every app of the realm its names under these keys.
REALM_PREFIX = "REALM_"


def setting_name(field: str, prefix: str = ENVIRONMENT_PREFIX) -> str:
    """The environment variable that sets a field of a settings class with that prefix."""
    return f"{prefix}{field}".upper()


def _require_absolute_path(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("must be an absolute path")
    return path


def _require_postgres_url_without_password(url: str) -> str:
    try:
        parsed = urlsplit(url)
        _ = parsed.port
    except ValueError:
        # The parser's messages quote parts of the URL, which may hold the password.
        raise ValueError("must be a postgresql URL") from None
    # A colon with no digits after it names a port that is empty, which the engine refuses with a traceback.
    if parsed.scheme != "postgresql" or parsed.netloc.endswith(":"):
        raise ValueError("must be a postgresql URL")
    if not (parsed.hostname and parsed.username and parsed.path.removeprefix("/")):
        raise ValueError("must name a host, a user and a database")
    if parsed.password is not None:
        raise ValueError("must not carry a password")
    # libpq reads query parameters over the authority, so any of them can redirect the password; SQLAlchemy reads a `?`
    # after a `#` as one, which urlsplit calls part of the fragment.
    if "?" in url or "#" in url:
        raise ValueError("must not carry query parameters")
    return url


def _require_ip_address_or_host_name(host: str) -> str:
    if _HOST_NAME.fullmatch(host) and len(host) <= _HOST_NAME_LIMIT:
        return host
    try:
        ip_address(host)
    except ValueError:
        raise ValueError("must be an IP address or a host name") from None
    return host


def _require_origin_without_path(origin: str) -> str:
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or origin != f"{parsed.scheme}://{parsed.netloc}":
        raise ValueError("must be an origin without a path")
    return origin


def _group_path(value: object) -> object:
    return GroupPath(value) if isinstance(value, str) else value


def _trusted_proxies(value: object) -> object:
    return TrustedProxies.parse(value) if isinstance(value, str) else value


AbsolutePath = Annotated[Path, AfterValidator(_require_absolute_path)]
PasswordlessPostgresUrl = Annotated[str, AfterValidator(_require_postgres_url_without_password)]
Origin = Annotated[str, AfterValidator(_require_origin_without_path)]
ListenHost = Annotated[str, AfterValidator(_require_ip_address_or_host_name)]
# NoDecode, because pydantic-settings counts a dataclass as complex and would JSON-decode the value first.
RealmGroup = Annotated[GroupPath, NoDecode, BeforeValidator(_group_path)]
ProxyNetworks = Annotated[TrustedProxies, NoDecode, BeforeValidator(_trusted_proxies)]


class DatabaseSettings(BaseSettings):
    """The settings `board migrate` and `board serve` read."""

    # The settings are secrets or name them, so a refusal never echoes an input.
    model_config = SettingsConfigDict(env_prefix=ENVIRONMENT_PREFIX, hide_input_in_errors=True)

    # Names the database without its password, which the file holds.
    database_url: PasswordlessPostgresUrl = Field(repr=False)
    database_password_file: AbsolutePath = Field(repr=False)


class ListenSettings(BaseSettings):
    """Where `board serve` listens; `--host` overrides it."""

    model_config = SettingsConfigDict(env_prefix=ENVIRONMENT_PREFIX, hide_input_in_errors=True)

    host: ListenHost = DEFAULT_LISTEN_HOST


class SignInSettings(BaseSettings):
    """What `board serve` needs to sign people in; `board migrate` reads none of it."""

    model_config = SettingsConfigDict(env_prefix=ENVIRONMENT_PREFIX, hide_input_in_errors=True)

    # The realm's address; its discovery document names the endpoints.
    oidc_issuer: str
    # Where people reach Board, which the issuer sends them back to.
    public_origin: Origin
    # The proxies whose forwarding headers name the client: addresses and CIDR blocks, comma-separated.
    trusted_proxies: ProxyNetworks
    session_secret_file: AbsolutePath = Field(repr=False)
    oidc_client_secret_file: AbsolutePath = Field(repr=False)


class RealmSettings(BaseSettings):
    """The names of Board's objects in the realm, all required but the people client; an empty value is missing."""

    model_config = SettingsConfigDict(env_prefix=REALM_PREFIX, env_ignore_empty=True, hide_input_in_errors=True)

    # The client Board signs people in as.
    client_id: str = Field(min_length=1)
    # The group whose members sign in, and the group of those who administer.
    login_group: RealmGroup
    admin_group: RealmGroup
    # What `/mcp` admits: the group, the scope and the client of an agent's token, and the group of agent accounts.
    mcp_group: RealmGroup
    mcp_scope: str = Field(min_length=1)
    agent_group: RealmGroup
    mcp_client_id: str = Field(min_length=1)
    # The client whose access token reaches the people routes; without it neither route exists.
    people_client_id: str | None = Field(default=None, min_length=1)


def _setting_of(settings_class: type[BaseSettings], field: str) -> str:
    """The environment variable of a field of `settings_class`."""
    return setting_name(field, str(settings_class.model_config.get("env_prefix", "")))


HOST_SETTING = _setting_of(ListenSettings, "host")
DATABASE_URL_SETTING = _setting_of(DatabaseSettings, "database_url")
DATABASE_PASSWORD_FILE_SETTING = _setting_of(DatabaseSettings, "database_password_file")
OIDC_ISSUER_SETTING = _setting_of(SignInSettings, "oidc_issuer")
PUBLIC_ORIGIN_SETTING = _setting_of(SignInSettings, "public_origin")
SESSION_SECRET_FILE_SETTING = _setting_of(SignInSettings, "session_secret_file")
OIDC_CLIENT_SECRET_FILE_SETTING = _setting_of(SignInSettings, "oidc_client_secret_file")
CLIENT_ID_SETTING = _setting_of(RealmSettings, "client_id")
LOGIN_GROUP_SETTING = _setting_of(RealmSettings, "login_group")
ADMIN_GROUP_SETTING = _setting_of(RealmSettings, "admin_group")
MCP_GROUP_SETTING = _setting_of(RealmSettings, "mcp_group")
MCP_SCOPE_SETTING = _setting_of(RealmSettings, "mcp_scope")
AGENT_GROUP_SETTING = _setting_of(RealmSettings, "agent_group")
MCP_CLIENT_ID_SETTING = _setting_of(RealmSettings, "mcp_client_id")


def _cause_of(error_type: str) -> str:
    return "missing" if error_type == "missing" else "malformed"


def _read[Settings: BaseSettings](settings_class: type[Settings]) -> Settings:
    """The settings, or a refusal with one line per setting that is missing or malformed; a value never appears."""
    try:
        return settings_class()
    except ValidationError as invalid:
        problems = invalid.errors(include_url=False, include_context=False, include_input=False)
        lines = [
            f"{_setting_of(settings_class, str(problem['loc'][0]))} is {_cause_of(problem['type'])}"
            for problem in problems
        ]
        raise StartRefusedError("\n".join(lines)) from None


def read_database_settings() -> DatabaseSettings:
    return _read(DatabaseSettings)


def read_listen_settings() -> ListenSettings:
    return _read(ListenSettings)


def read_sign_in_settings() -> SignInSettings:
    return _read(SignInSettings)


def read_realm_settings() -> RealmSettings:
    return _read(RealmSettings)


def read_sign_in_and_realm_settings() -> tuple[SignInSettings, RealmSettings]:
    """Both reads, refused together with one line for every setting either one misses or finds malformed."""
    refusals: list[str] = []
    sign_in = realm = None
    try:
        sign_in = read_sign_in_settings()
    except StartRefusedError as refused:
        refusals.append(str(refused))
    try:
        realm = read_realm_settings()
    except StartRefusedError as refused:
        refusals.append(str(refused))
    if sign_in is None or realm is None:
        raise StartRefusedError("\n".join(refusals))
    return sign_in, realm
