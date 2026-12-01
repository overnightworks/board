import socket
from typing import TYPE_CHECKING
from uuid import uuid4

import logline.testing
import pytest

from board.host.main import main
from board.web.page_build import APP_DIRECTORY, BUILT_LANG, SHELL_FILE
from tests.support.scratch_database import ScratchDatabase, scratch_database

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def build_directory(tmp_path: Path) -> Path:
    """A page build as `make frontend` writes it: one shell carrying the built `lang`, and one asset."""
    directory = tmp_path / "build"
    (directory / APP_DIRECTORY).mkdir(parents=True)
    (directory / SHELL_FILE).write_bytes(b"<!doctype html>" + BUILT_LANG + b"<body>shell</body></html>")
    (directory / APP_DIRECTORY / "entry.js").write_text("console.log('board');")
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
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"postgresql://board@127.0.0.1:{port}/board"
    password_file = tmp_path / "unreachable-database-password"
    password_file.write_text(f"{uuid4().hex}\n")
    monkeypatch.setenv("BOARD_DATABASE_URL", url)
    monkeypatch.setenv("BOARD_DATABASE_PASSWORD_FILE", str(password_file))
    return url
