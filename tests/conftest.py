from typing import TYPE_CHECKING
from uuid import uuid4

import logline.testing
import pytest
from agents.mcp_wire import MCP_ENDPOINT_PATH

from board.host.main import main
from tests.support.loopback import LOOPBACK_HOST, free_port
from tests.support.object_store import Garage, the_runs_garage
from tests.support.page_build import write_page_build
from tests.support.people import PEOPLE_CLIENT_ID, PEOPLE_CLIENT_SETTING
from tests.support.scratch_database import ScratchDatabase, database_environment, scratch_database
from tests.support.sign_in import PUBLIC_ORIGIN, fake_issuer, new_secret, serve_environment

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from webauth.testing import FakeIssuer


@pytest.fixture
def build_directory(tmp_path: Path) -> Path:
    return write_page_build(tmp_path / "build")


@pytest.fixture
def client_secret() -> str:
    """The secret the realm's client holds: the issuer checks it and the client secret file holds it."""
    return new_secret()


@pytest.fixture
def issuer(client_secret: str) -> FakeIssuer:
    return fake_issuer(client_secret)


@pytest.fixture
def sign_in_settings(tmp_path: Path, client_secret: str, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """The environment `board serve` reads for its sign-in, set; the values are returned for tests that change one."""
    environment = serve_environment(tmp_path, client_secret)
    for name, value in environment.items():
        monkeypatch.setenv(name, value)
    return environment


@pytest.fixture
def people_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """The people client the app's people routes admit, set in the environment `board serve` reads."""
    monkeypatch.setenv(PEOPLE_CLIENT_SETTING, PEOPLE_CLIENT_ID)


@pytest.fixture
def garage(sign_in_settings: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> Garage:
    """The run's Garage, named by the environment `board serve` reads in place of the bucket nothing reaches."""
    return the_runs_garage(monkeypatch)


@pytest.fixture
def mcp_url() -> str:
    """The audience of the tokens the tests make for Board's MCP endpoint."""
    return f"{PUBLIC_ORIGIN}{MCP_ENDPOINT_PATH}"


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
