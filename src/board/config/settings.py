"""Board's settings, read from the environment; the passwordless database URL check is a predecessor that
overnightworks/webauth#973 replaces. A secret arrives only as a file the setting names."""

from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import AfterValidator, Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from board.config.secret_files import StartRefusedError

ENVIRONMENT_PREFIX = "BOARD_"


def setting_name(field: str) -> str:
    """The environment variable that sets a field of `DatabaseSettings`."""
    return f"{ENVIRONMENT_PREFIX}{field}".upper()


def _require_absolute_path(path: Path) -> Path:
    if not path.is_absolute():
        raise ValueError("must be an absolute path")
    return path


def _require_postgres_url_without_password(url: str) -> str:
    try:
        parsed = urlsplit(url)
        parsed.port  # noqa: B018 - reading it raises for a malformed port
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


AbsolutePath = Annotated[Path, AfterValidator(_require_absolute_path)]
PasswordlessPostgresUrl = Annotated[str, AfterValidator(_require_postgres_url_without_password)]


class DatabaseSettings(BaseSettings):
    """The settings `board migrate` and `board serve` read."""

    # The settings are secrets or name them, so a refusal never echoes an input.
    model_config = SettingsConfigDict(env_prefix=ENVIRONMENT_PREFIX, hide_input_in_errors=True)

    # Names the database without its password, which the file holds.
    database_url: PasswordlessPostgresUrl = Field(repr=False)
    database_password_file: AbsolutePath = Field(repr=False)


def read_database_settings() -> DatabaseSettings:
    """The settings, or a refusal with one line per setting that is missing or malformed; a value never appears."""
    try:
        return DatabaseSettings()  # pyright: ignore[reportCallIssue] - pydantic-settings reads the fields from the environment
    except ValidationError as invalid:
        lines = [
            f"{setting_name(str(error['loc'][0]))} is {'missing' if error['type'] == 'missing' else 'malformed'}"
            for error in invalid.errors(include_url=False, include_context=False, include_input=False)
        ]
        raise StartRefusedError("\n".join(lines)) from None
