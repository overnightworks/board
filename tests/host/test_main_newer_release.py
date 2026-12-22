"""`board serve` and `board migrate` on a database a newer release has migrated: its release floor says whether this
image may run on it."""

from http import HTTPStatus
from typing import TYPE_CHECKING, Final, LiteralString

import pytest
from fastapi.testclient import TestClient

from board.config.settings import DATABASE_URL_SETTING
from board.host.main import MIGRATE_COMMAND, SERVE_COMMAND, main
from tests.support.migrations import upgrade_database, with_later_revisions
from tests.support.serve import serve_and_run
from tests.support.sign_in import PUBLIC_ORIGIN, member_claims, sign_in

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from fastapi import FastAPI
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]

# A newer release's migration that only expands: a new table, a nullable column and a defaulted required one.
EXPANDING_RELEASE: Final = (
    "CREATE TABLE added (id integer PRIMARY KEY)",
    "ALTER TABLE accounts ADD COLUMN added text",
    "ALTER TABLE sessions ADD COLUMN added text NOT NULL DEFAULT 'x'",
)
NEWER_REVISION = "later_1"
RAISE_THE_FLOOR: Final = "UPDATE release_floor SET revision = 'later_1'"
# The chain's first revision, older than the head of any image that has a floor.
LOWER_THE_FLOOR: Final = "UPDATE release_floor SET revision = '0001'"
BOTH_COMMANDS = [SERVE_COMMAND, MIGRATE_COMMAND]


@pytest.fixture
def image_head(migrated_database: ScratchDatabase) -> str:
    """The revision this image's `board migrate` leaves a database at."""
    [revision] = migrated_database.versions()
    return revision


@pytest.fixture
def newer_database(migrated_database: ScratchDatabase, image_head: str, tmp_path: Path) -> ScratchDatabase:
    """The database after a newer release's expanding migration."""
    upgrade_database(config=with_later_revisions(tmp_path / "newer-release", EXPANDING_RELEASE))
    return migrated_database


def run(command: str, build_directory: Path, issuer: FakeIssuer) -> None:
    """`board serve` or `board migrate` over the environment; serve ends once its app is built."""
    if command == MIGRATE_COMMAND:
        main([MIGRATE_COMMAND])
    else:
        serve_and_run(build_directory, issuer, lambda _app: None)


def state(database: ScratchDatabase) -> tuple[list[str], list[str], Sequence[object]]:
    """The revisions, the tables and the floor, as far as the database has one."""
    tables = database.tables()
    floor = database.rows("SELECT revision FROM release_floor") if "release_floor" in tables else []
    return database.versions(), tables, floor


def test_serve_signs_a_person_in_on_a_database_a_newer_release_only_expanded(
    newer_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    answers: list[int] = []

    def ask_the_app(app: FastAPI) -> None:
        with TestClient(app, base_url=PUBLIC_ORIGIN, follow_redirects=False) as client:
            answers.append(client.get("/health").status_code)
            sign_in(client, issuer, "subject-anna", member_claims())
            answers.append(client.get("/api/account").status_code)

    serve_and_run(build_directory, issuer, ask_the_app)

    assert answers == [HTTPStatus.OK, HTTPStatus.OK]
    assert newer_database.versions() == [NEWER_REVISION]


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param([], id="only-expanded"),
        pytest.param([LOWER_THE_FLOOR], id="a-floor-older-than-this-images-head"),
        pytest.param(["INSERT INTO alembic_version SELECT revision FROM release_floor"], id="beside-a-known-revision"),
    ],
)
@pytest.mark.parametrize("command", BOTH_COMMANDS)
def test_an_image_the_floor_admits_runs_and_leaves_the_database_as_it_is(
    newer_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    command: str,
    changes: Sequence[LiteralString],
) -> None:
    with newer_database.connect() as connection:
        for change in changes:
            connection.execute(change)
    before = state(newer_database)

    run(command, build_directory, issuer)

    assert state(newer_database) == before


def behind_the_floor(image_head: str) -> str:
    return (
        f"a newer image migrated the database, and only an image that has schema revision {NEWER_REVISION} may run on"
        f" it; this image ends at {image_head}, so start the newer image again"
    )


def nothing_says_who_may_run(_image_head: str) -> str:
    return (
        "the database is at a schema this image does not know, and nothing in it says which images may run on it;"
        f" check that {DATABASE_URL_SETTING} names Board's database"
    )


@pytest.mark.parametrize(
    ("changes", "line"),
    [
        pytest.param([RAISE_THE_FLOOR], behind_the_floor, id="behind-a-raised-floor"),
        pytest.param(
            ["INSERT INTO alembic_version SELECT revision FROM release_floor", RAISE_THE_FLOOR],
            behind_the_floor,
            id="behind-a-raised-floor-beside-a-known-revision",
        ),
        pytest.param(["DROP TABLE release_floor"], nothing_says_who_may_run, id="no-floor-table"),
        pytest.param(["DELETE FROM release_floor"], nothing_says_who_may_run, id="no-floor-row"),
    ],
)
@pytest.mark.parametrize("command", BOTH_COMMANDS)
def test_an_image_that_may_not_run_refuses_in_one_line_and_changes_nothing(
    newer_database: ScratchDatabase,
    image_head: str,
    build_directory: Path,
    issuer: FakeIssuer,
    capsys: pytest.CaptureFixture[str],
    command: str,
    changes: Sequence[LiteralString],
    line: Callable[[str], str],
) -> None:
    with newer_database.connect() as connection:
        for change in changes:
            connection.execute(change)
    before = state(newer_database)
    capsys.readouterr()

    with pytest.raises(SystemExit) as refusal:
        run(command, build_directory, issuer)

    assert refusal.value.code == 1
    output = capsys.readouterr()
    assert output.err.splitlines() == [line(image_head)]
    assert newer_database.password not in output.out + output.err
    assert state(newer_database) == before
