from typing import TYPE_CHECKING
from uuid import uuid4

import logline.testing
import pytest

from board.host.main import main
from board.web.words import LANGUAGES
from tests.support.loopback import LOOPBACK_HOST, free_port
from tests.support.scratch_database import ScratchDatabase, database_environment, scratch_database

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


SIGN_IN_PAGE_NAMES = ("login", "login-failed", "no-access")
ROUTE_ANNOUNCER_CHUNK = (
    'const announcer=`<div id="svelte-announcer" aria-live="assertive" style="position: absolute; width: 1px">`;'
)


def page_of(name: str, language: str = "en") -> str:
    """A page of a build, as the static adapter writes it: one `html` tag with the language the page was built in."""
    return f'<!doctype html><html lang="{language}"><head><title>{name}</title></head><body>{name}</body></html>'


@pytest.fixture
def build_directory(tmp_path: Path) -> Path:
    """A page build as `make frontend` writes it: the shell, an asset, the chunk that writes the route announcer,
    and the three sign-in pages for each language."""
    directory = tmp_path / "build"
    immutable = directory / "_app" / "immutable"
    immutable.mkdir(parents=True)
    (directory / "index.html").write_text(page_of("shell"))
    (directory / "_app" / "entry.js").write_text("console.log('board');")
    (immutable / "announcer.js").write_text(ROUTE_ANNOUNCER_CHUNK)
    for language in LANGUAGES:
        (directory / language).mkdir()
        for name in SIGN_IN_PAGE_NAMES:
            (directory / language / f"{name}.html").write_text(page_of(name, language))
    return directory


@pytest.fixture
def logging_restored() -> Iterator[None]:
    """The logging state of the process as it was, whatever `main` configures."""
    with logline.testing.configured("board"):
        yield


@pytest.fixture
def empty_database(worker_id: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ScratchDatabase]:
    """A new empty database, and the environment `board` reads names it."""
    with scratch_database(worker_id, tmp_path) as database:
        for name, value in database.environment.items():
            monkeypatch.setenv(name, value)
        yield database


@pytest.fixture
def migrated_database(empty_database: ScratchDatabase, logging_restored: None) -> ScratchDatabase:
    """The database after `board migrate`."""
    main(["migrate"])
    return empty_database


@pytest.fixture
def unreachable_database_url(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """The URL of a database on a port nobody listens on, which the environment `board` reads names."""
    url = f"postgresql://board@{LOOPBACK_HOST}:{free_port()}/board"
    password_file = tmp_path / "unreachable-database-password"
    password_file.write_text(f"{uuid4().hex}\n")
    for name, value in database_environment(url, password_file).items():
        monkeypatch.setenv(name, value)
    return url
