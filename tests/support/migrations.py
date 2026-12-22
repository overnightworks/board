"""Board's migration chain as a test drives it: upgraded to any revision through the real `env.py`, continued by the
revisions of a newer release that this image does not hold, and the release floor read beside it."""

import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from board.config.settings import read_database_settings
from board.store.postgres import MIGRATIONS_DIRECTORY, alembic_config, database_engine
from board.store.schema import release_floor

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from alembic.config import Config
    from sqlalchemy import Connection

FLOOR_ROW: Final = text("SELECT revision, xmin::text AS written_by FROM release_floor")


def with_later_revisions(directory: Path, *revisions: Sequence[str]) -> Config:
    """Board's chain followed by one revision per entry of `revisions`, each running that entry's statements. The
    revisions are `later_1`, `later_2` and on, written into `directory`."""
    directory.mkdir()
    config = alembic_config()
    down_revision = ScriptDirectory.from_config(config).get_current_head()
    for number, statements in enumerate(revisions, start=1):
        revision = f"later_{number}"
        body = "".join(f"    op.execute({statement!r})\n" for statement in statements) or "    pass\n"
        (directory / f"{revision}.py").write_text(
            f"from alembic import op\n\nrevision = {revision!r}\ndown_revision = {down_revision!r}\n\n\n"
            f"def upgrade():\n{body}"
        )
        down_revision = revision
    config.set_main_option("path_separator", "os")
    config.set_main_option(
        "version_locations", os.pathsep.join((str(MIGRATIONS_DIRECTORY / "versions"), str(directory)))
    )
    return config


def upgrade_database(revision: str = "head", *, config: Config | None = None) -> None:
    """Upgrades the database the environment names to `revision` of `config`'s chain, by default Board's own."""
    config = config or alembic_config()
    with database_engine(read_database_settings()) as engine, engine.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, revision)


@dataclass(frozen=True)
class FloorRow:
    revision: str
    # The transaction that last wrote the row.
    written_by: str


def floor_row(connection: Connection) -> FloorRow | None:
    if not inspect(connection).has_table(release_floor.name):
        return None
    row = connection.execute(FLOOR_ROW).one_or_none()
    return None if row is None else FloorRow(row.revision, row.written_by)
