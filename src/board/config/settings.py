"""Board's settings, read from the environment; the database URL must name no password and the Redis URL no
credentials. A secret arrives only as a file the setting names."""

import re
from dataclasses import dataclass
from enum import StrEnum
from ipaddress import ip_address
from pathlib import Path
from typing import TYPE_CHECKING, Annotated
from urllib.parse import urlsplit

from agents.config import SharingSource
from pydantic import AfterValidator, AnyHttpUrl, BeforeValidator, Field, ValidationError
from pydantic_core import PydanticCustomError
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from webauth.admission import GroupPath
from webauth.proxies import TrustedProxies

from board.config.secret_files import StartRefusedError

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic_core import ErrorDetails

ENVIRONMENT_PREFIX = "BOARD_"
# Loopback, so that a bare run on a workstation is not reachable from the network.
DEFAULT_LISTEN_HOST = "127.0.0.1"
# RFC 1123: dot-separated labels of letters, digits and inner hyphens, each at most 63 characters.
_HOST_NAME = re.compile(r"(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*")
_HOST_NAME_LIMIT = 253
_REDIS_URL_PREFIXES = ("redis://", "rediss://")
# One database number, or none; ASCII digits only, which Redis reads.
_REDIS_DATABASE_PATH = re.compile(r"(/\d+)?", re.ASCII)
# The type of the error a rule of a setting raises; the refusal line then carries the rule, whose text holds no value.
_RULE_ERROR_TYPE = "setting_rule"
# The platform hands every app of the realm its names under these keys.
REALM_PREFIX = "REALM_"
# boto3 reads its own settings under these names.
AWS_PREFIX = "AWS_"
MESSENGER_PREFIX = f"{ENVIRONMENT_PREFIX}MESSENGER_"
# The rule boto3 holds a bucket's name to, when a call names it.
_BUCKET_NAME = r"^[A-Za-z0-9._-]{1,255}$"
# The rule boto3 holds a region to: one host label that is not all digits.
_REGION = re.compile(r"(?!\d+$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)", re.ASCII)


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


class RedisUrlRule(StrEnum):
    """What a refused Redis URL must be; the refusal line names it."""

    SCHEME = "must be a redis or rediss URL"
    HOST = "must name a host"
    PORT = "must carry no port or a numeric one"
    CREDENTIALS = "must carry no user and no password"
    PATH = "must end in no path or one database number"
    QUERY_OR_FRAGMENT = "must carry no query and no fragment"


def _broken(rule: RedisUrlRule) -> PydanticCustomError:
    return PydanticCustomError(_RULE_ERROR_TYPE, "{rule}", {"rule": rule.value})


def _require_redis_url_without_credentials(url: str) -> str:
    try:
        parsed = urlsplit(url)
    except ValueError:
        # An unclosed bracket in the host; the parser's messages quote parts of the URL.
        raise _broken(RedisUrlRule.HOST) from None
    # redis-py reads the scheme off the raw URL, while urlsplit drops control characters and whitespace before it.
    if not url.lower().startswith(_REDIS_URL_PREFIXES):
        raise _broken(RedisUrlRule.SCHEME)
    if not parsed.hostname:
        raise _broken(RedisUrlRule.HOST)
    try:
        # Reading the port validates it; a colon with no digits after it names an empty one.
        _ = parsed.port
    except ValueError:
        raise _broken(RedisUrlRule.PORT) from None
    if parsed.netloc.endswith(":"):
        raise _broken(RedisUrlRule.PORT)
    if "@" in parsed.netloc:
        raise _broken(RedisUrlRule.CREDENTIALS)
    if not _REDIS_DATABASE_PATH.fullmatch(parsed.path):
        raise _broken(RedisUrlRule.PATH)
    # redis-py reads query parameters over the options the client is built with, such as its timeouts; an empty query
    # or fragment leaves no trace in the parsed URL.
    if "?" in url or "#" in url:
        raise _broken(RedisUrlRule.QUERY_OR_FRAGMENT)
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


def _require_dialable_origin(origin: str) -> str:
    """An origin a client can dial; boto3 and httpx2 meet another host or port only once they use the address."""
    parsed = urlsplit(origin)
    if "@" in parsed.netloc or parsed.netloc.endswith(":"):
        raise ValueError("must carry no user and no empty port")
    # Reading the port validates it.
    _ = parsed.port
    # Python reads any IPv6 zone and boto3 only some.
    if "%" in parsed.netloc:
        raise ValueError("must carry no IPv6 zone")
    _require_ip_address_or_host_name(parsed.hostname or "")
    return origin


def _require_client_host(url: str) -> str:
    """A host the messenger's clients can dial: they read a name that ends in digits as an IPv4 address."""
    host = urlsplit(url).hostname or ""
    if host.rpartition(".")[2].isdigit():
        ip_address(host)
    else:
        _require_ip_address_or_host_name(host)
    return url


def _require_region(region: str) -> str:
    if not _REGION.fullmatch(region):
        raise ValueError("must be a region name")
    return region


def _sharing_source(value: object) -> object:
    return SharingSource(url=value) if isinstance(value, str) else value


def _group_path(value: object) -> object:
    return GroupPath(value) if isinstance(value, str) else value


def _trusted_proxies(value: object) -> object:
    return TrustedProxies.parse(value) if isinstance(value, str) else value


AbsolutePath = Annotated[Path, AfterValidator(_require_absolute_path)]
PasswordlessPostgresUrl = Annotated[str, AfterValidator(_require_postgres_url_without_password)]
CredentiallessRedisUrl = Annotated[str, AfterValidator(_require_redis_url_without_credentials)]
Origin = Annotated[str, AfterValidator(_require_origin_without_path)]
ListenHost = Annotated[str, AfterValidator(_require_ip_address_or_host_name)]
DialableOrigin = Annotated[Origin, AfterValidator(_require_dialable_origin)]
Region = Annotated[str, AfterValidator(_require_region)]
MessengerOrigin = Annotated[DialableOrigin, AfterValidator(_require_client_host)]
# Checked before pydantic parses it, which rewrites a host's spelling.
TokenEndpoint = Annotated[AnyHttpUrl, BeforeValidator(_require_client_host)]
# NoDecode, because pydantic-settings counts a model or a dataclass as complex and would JSON-decode the value first.
SharingAddress = Annotated[SharingSource, NoDecode, BeforeValidator(_sharing_source)]
RealmGroup = Annotated[GroupPath, NoDecode, BeforeValidator(_group_path)]
ProxyNetworks = Annotated[TrustedProxies, NoDecode, BeforeValidator(_trusted_proxies)]


class DatabaseSettings(BaseSettings):
    """The settings `board migrate` and `board serve` read."""

    # The settings are secrets or name them, so a refusal never echoes an input.
    model_config = SettingsConfigDict(env_prefix=ENVIRONMENT_PREFIX, hide_input_in_errors=True)

    # Names the database without its password, which the file holds.
    database_url: PasswordlessPostgresUrl = Field(repr=False)
    database_password_file: AbsolutePath = Field(repr=False)


class RedisSettings(BaseSettings):
    """Where `board serve` keeps the front's listens and wakes; `board migrate` reads none of it."""

    model_config = SettingsConfigDict(env_prefix=ENVIRONMENT_PREFIX, hide_input_in_errors=True)

    # The Redis as `redis://<host>:<port>/<database>` or over `rediss`; no credentials, no query.
    redis_url: CredentiallessRedisUrl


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


class BucketSettings(BaseSettings):
    """The bucket `board serve` keeps people's files in; an empty value is missing."""

    model_config = SettingsConfigDict(env_prefix=ENVIRONMENT_PREFIX, env_ignore_empty=True, hide_input_in_errors=True)

    s3_bucket: str = Field(pattern=_BUCKET_NAME)


class SharingListSettings(BaseSettings):
    """Where `board serve` reads who shares places with agents; an empty value is missing."""

    model_config = SettingsConfigDict(env_prefix=ENVIRONMENT_PREFIX, env_ignore_empty=True, hide_input_in_errors=True)

    # platform's people-sharing list, over http: it serves no TLS inside the cluster, so no setting names a CA file.
    sharing_list_url: SharingAddress


class AwsSettings(BaseSettings):
    """How boto3 reaches the bucket. boto3 reads these names itself; Board checks them because without the endpoint it
    would reach AWS. An empty value is missing."""

    model_config = SettingsConfigDict(env_prefix=AWS_PREFIX, env_ignore_empty=True, hide_input_in_errors=True)

    endpoint_url_s3: DialableOrigin = Field(repr=False)
    default_region: Region
    shared_credentials_file: AbsolutePath = Field(repr=False)


class MessengerSettings(BaseSettings):
    """What `board-messenger` reads, all required; the server reads none of it. An empty value is missing."""

    model_config = SettingsConfigDict(env_prefix=MESSENGER_PREFIX, env_ignore_empty=True, hide_input_in_errors=True)

    # Where Board is reached; its `/mcp` lies under it.
    origin: MessengerOrigin
    # The realm's token endpoint and the agent account's client there.
    token_endpoint: TokenEndpoint
    client_id: str = Field(min_length=1)
    scope: str = Field(min_length=1)
    client_secret_file: AbsolutePath = Field(repr=False)


def _setting_of(settings_class: type[BaseSettings], field: str) -> str:
    """The environment variable of a field of `settings_class`."""
    return setting_name(field, str(settings_class.model_config.get("env_prefix", "")))


HOST_SETTING = _setting_of(ListenSettings, "host")
DATABASE_URL_SETTING = _setting_of(DatabaseSettings, "database_url")
REDIS_URL_SETTING = _setting_of(RedisSettings, "redis_url")
DATABASE_PASSWORD_FILE_SETTING = _setting_of(DatabaseSettings, "database_password_file")
OIDC_ISSUER_SETTING = _setting_of(SignInSettings, "oidc_issuer")
PUBLIC_ORIGIN_SETTING = _setting_of(SignInSettings, "public_origin")
SESSION_SECRET_FILE_SETTING = _setting_of(SignInSettings, "session_secret_file")
OIDC_CLIENT_SECRET_FILE_SETTING = _setting_of(SignInSettings, "oidc_client_secret_file")
CLIENT_ID_SETTING = _setting_of(RealmSettings, "client_id")
LOGIN_GROUP_SETTING = _setting_of(RealmSettings, "login_group")
ADMIN_GROUP_SETTING = _setting_of(RealmSettings, "admin_group")
MCP_SCOPE_SETTING = _setting_of(RealmSettings, "mcp_scope")
MCP_CLIENT_ID_SETTING = _setting_of(RealmSettings, "mcp_client_id")
CREDENTIALS_FILE_SETTING = _setting_of(AwsSettings, "shared_credentials_file")
MESSENGER_SECRET_FILE_SETTING = _setting_of(MessengerSettings, "client_secret_file")


def _refusal_line(settings_class: type[BaseSettings], problem: ErrorDetails) -> str:
    setting = _setting_of(settings_class, str(problem["loc"][0]))
    if problem["type"] == "missing":
        return f"{setting} is missing"
    if problem["type"] == _RULE_ERROR_TYPE:
        return f"{setting} is malformed: {problem['msg']}"
    return f"{setting} is malformed"


def _read[Settings: BaseSettings](settings_class: type[Settings]) -> Settings:
    """The settings, or a refusal with one line per setting that is missing or malformed; a value never appears."""
    try:
        return settings_class()
    except ValidationError as invalid:
        problems = invalid.errors(include_url=False, include_context=False, include_input=False)
        raise StartRefusedError("\n".join(_refusal_line(settings_class, problem) for problem in problems)) from None


def read_messenger_settings() -> MessengerSettings:
    return _read(MessengerSettings)


def read_database_settings() -> DatabaseSettings:
    return _read(DatabaseSettings)


def read_listen_settings() -> ListenSettings:
    return _read(ListenSettings)


def read_sign_in_settings() -> SignInSettings:
    return _read(SignInSettings)


def read_realm_settings() -> RealmSettings:
    return _read(RealmSettings)


def read_redis_settings() -> RedisSettings:
    return _read(RedisSettings)


def read_bucket_settings() -> BucketSettings:
    return _read(BucketSettings)


def read_aws_settings() -> AwsSettings:
    return _read(AwsSettings)


def read_sharing_list_settings() -> SharingListSettings:
    return _read(SharingListSettings)


@dataclass(frozen=True)
class ObjectStoreSettings:
    """The bucket and how boto3 reaches it."""

    bucket: BucketSettings
    aws: AwsSettings


@dataclass(frozen=True)
class ServeSettings:
    """What `board serve` reads beyond the database and the listen host."""

    sign_in: SignInSettings
    realm: RealmSettings
    redis: RedisSettings
    object_store: ObjectStoreSettings
    sharing_list: SharingListSettings


def _attempt[Settings](read: Callable[[], Settings], refusals: list[str]) -> Settings | None:
    """The settings `read` returns, or none with its refusal added to `refusals`."""
    try:
        return read()
    except StartRefusedError as refused:
        refusals.append(str(refused))
        return None


def read_serve_settings() -> ServeSettings:
    """Every read, refused together with one line for every setting any of them misses or finds malformed."""
    refusals: list[str] = []
    sign_in = _attempt(read_sign_in_settings, refusals)
    realm = _attempt(read_realm_settings, refusals)
    redis = _attempt(read_redis_settings, refusals)
    bucket = _attempt(read_bucket_settings, refusals)
    aws = _attempt(read_aws_settings, refusals)
    sharing_list = _attempt(read_sharing_list_settings, refusals)
    if sign_in is None or realm is None or redis is None or bucket is None or aws is None or sharing_list is None:
        raise StartRefusedError("\n".join(refusals))
    return ServeSettings(sign_in, realm, redis, ObjectStoreSettings(bucket, aws), sharing_list)
