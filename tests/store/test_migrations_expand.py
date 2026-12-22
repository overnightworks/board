"""A migration that takes something away from the release before it writes the release floor.

The check reads columns, constraints and unique indexes. It does not see:

- a rule over only new columns that the older image's rows break through the default: a check, or a unique rule, which
  fails at the second insert;
- a delete blocked less directly: `SET NULL` onto a NOT NULL column, or a new table that cascades from an old one and is
  itself held by a restricting key;
- row-level security, triggers, functions, views, enum types;
- a new column typed with a NOT NULL domain, which the catalog marks neither NOT NULL nor defaulted;
- rewritten data and new meanings of values, including one the older code cannot read;
- whether the floor's value is right.

A migration that does one of these writes the floor without being told to."""

from typing import TYPE_CHECKING, Final

import pytest

from board.config.settings import read_database_settings
from board.store.postgres import alembic_config, database_engine
from tests.support.migrations import with_later_revisions
from tests.support.schema_contractions import catalog, taken_away, walk

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

# The schema a step under test changes.
SCHEMA_BEFORE: Final = (
    "CREATE TABLE other (id integer PRIMARY KEY)",
    "CREATE TABLE scratch (id integer PRIMARY KEY, name text, kept text NOT NULL DEFAULT 'x', other_id integer,"
    " status text, CONSTRAINT scratch_status_is_known CHECK (status IN ('a', 'b')))",
    "CREATE UNIQUE INDEX scratch_other_while_kept ON scratch (other_id) WHERE kept = 'x'",
    "CREATE INDEX plain ON scratch (name)",
    "CREATE TABLE base (id integer PRIMARY KEY)",
    "CREATE TABLE keyed (id integer PRIMARY KEY, other_id integer REFERENCES base (id) ON DELETE CASCADE)",
)
WIDEN_STATUS: Final = (
    "ALTER TABLE scratch DROP CONSTRAINT scratch_status_is_known, "
    "ADD CONSTRAINT scratch_status_is_known CHECK (status IN ('a', 'b', 'c'))"
)


def a_key_from_a_new_table(delete_rule: str) -> str:
    return f"CREATE TABLE added (id integer PRIMARY KEY, other_id integer REFERENCES other (id) {delete_rule})"


def a_key_from_a_new_column(delete_rule: str) -> str:
    return f"ALTER TABLE scratch ADD COLUMN owner integer REFERENCES other (id) {delete_rule}"


def case(name: str, step: str, *named: str) -> object:
    return pytest.param(step, named, id=name)


@pytest.mark.parametrize(
    ("step", "named"),
    [
        case("drops-a-table", "DROP TABLE other", "other.id is dropped"),
        case("renames-a-table", "ALTER TABLE other RENAME TO another", "other.id is dropped"),
        case("drops-a-column", "ALTER TABLE scratch DROP COLUMN name", "scratch.name is dropped"),
        case("renames-a-column", "ALTER TABLE scratch RENAME COLUMN name TO title", "scratch.name is dropped"),
        case(
            "changes-a-type", "ALTER TABLE scratch ALTER COLUMN name TYPE varchar(5)", "scratch.name changes its type"
        ),
        case("makes-not-null", "ALTER TABLE scratch ALTER COLUMN name SET NOT NULL", "scratch.name becomes NOT NULL"),
        case(
            "adds-not-null-without-default",
            "ALTER TABLE scratch ADD COLUMN extra text NOT NULL",
            "scratch.extra is new and NOT NULL",
        ),
        case(
            "adds-a-required-column-with-a-key",
            "ALTER TABLE scratch ADD COLUMN owner integer NOT NULL REFERENCES other (id)",
            "scratch.owner is new and NOT NULL",
            "FOREIGN KEY (owner)",
        ),
        case("drops-a-default", "ALTER TABLE scratch ALTER COLUMN kept DROP DEFAULT", "scratch.kept loses or changes"),
        case(
            "changes-a-default",
            "ALTER TABLE scratch ALTER COLUMN kept SET DEFAULT 'y'",
            "scratch.kept loses or changes",
        ),
        # The older release's explicit values are refused from then on.
        case(
            "makes-a-column-an-identity-that-is-always-generated",
            "ALTER TABLE scratch ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY",
            "scratch.id changes its type",
        ),
        case("adds-a-unique-constraint", "ALTER TABLE scratch ADD UNIQUE (name)", "scratch gains UNIQUE (name)"),
        case("adds-a-unique-index", "CREATE UNIQUE INDEX scratch_name ON scratch (name)", "gains UNIQUE INDEX"),
        case(
            "adds-a-unique-index-beside-a-partial-one",
            "CREATE UNIQUE INDEX scratch_other ON scratch (other_id)",
            "gains UNIQUE INDEX btree (other_id)",
        ),
        case("drops-a-unique-index", "DROP INDEX scratch_other_while_kept", "scratch loses UNIQUE INDEX"),
        case(
            "changes-the-primary-key",
            "ALTER TABLE scratch DROP CONSTRAINT scratch_pkey, ADD PRIMARY KEY (kept)",
            "scratch loses PRIMARY KEY (id)",
        ),
        case("adds-an-exclusion", "ALTER TABLE scratch ADD EXCLUDE USING btree (name WITH =)", "gains EXCLUDE"),
        case("adds-a-check", "ALTER TABLE scratch ADD CHECK (length(name) > 1)", "scratch gains CHECK"),
        case(
            "adds-a-check-over-a-new-and-an-old-column",
            "ALTER TABLE scratch ADD COLUMN mode text, ADD CHECK (mode IN ('a', 'b') OR name IS NOT NULL)",
            "scratch gains CHECK",
        ),
        case(
            "narrows-a-list-of-values",
            "ALTER TABLE scratch DROP CONSTRAINT scratch_status_is_known, "
            "ADD CONSTRAINT scratch_status_is_known CHECK (status IN ('a'))",
            "scratch gains CHECK",
        ),
        case(
            "holds-back-an-admitted-value",
            "ALTER TABLE scratch ADD CONSTRAINT held_back CHECK (status <> ALL (ARRAY['a']))",
            "scratch gains CHECK",
        ),
        case(
            "replaces-a-list-with-a-format-a-value-misses",
            "ALTER TABLE scratch DROP CONSTRAINT scratch_status_is_known, "
            "ADD CONSTRAINT scratch_status_is_known CHECK (status ~ '^a$')",
            "scratch gains CHECK",
        ),
        case(
            "adds-a-format-to-a-column-without-one",
            "ALTER TABLE scratch ADD CONSTRAINT name_is_lower CHECK (name ~ '^[a-z]+$')",
            "scratch gains CHECK",
        ),
        # A changed check on an old column is flagged even when it only widens: the author writes the floor as it is.
        case("widens-a-list-of-values", WIDEN_STATUS, "scratch gains CHECK"),
        case(
            "widens-a-list-and-holds-the-new-value-back",
            WIDEN_STATUS + ", ADD CONSTRAINT held_back CHECK (status <> ALL (ARRAY['c']))",
            "scratch gains CHECK",
        ),
        case(
            "holds-back-a-value-not-admitted-yet",
            "ALTER TABLE scratch ADD CONSTRAINT held_back CHECK (status <> ALL (ARRAY['z']))",
            "scratch gains CHECK",
        ),
        case(
            "replaces-a-list-with-a-format-every-value-meets",
            "ALTER TABLE scratch DROP CONSTRAINT scratch_status_is_known, "
            "ADD CONSTRAINT scratch_status_is_known CHECK (status ~ '^[a-z]$')",
            "scratch gains CHECK",
        ),
        case(
            "adds-a-key-on-an-old-column",
            "ALTER TABLE scratch ADD FOREIGN KEY (other_id) REFERENCES other (id)",
            "scratch gains FOREIGN KEY",
        ),
        case("drops-a-key", "ALTER TABLE keyed DROP CONSTRAINT keyed_other_id_fkey", "keyed loses FOREIGN KEY"),
        case(
            "changes-a-keys-delete-rule",
            "ALTER TABLE keyed DROP CONSTRAINT keyed_other_id_fkey, "
            "ADD FOREIGN KEY (other_id) REFERENCES base (id) ON DELETE RESTRICT",
            "keyed loses FOREIGN KEY",
            "keyed gains FOREIGN KEY",
        ),
        case("new-table-restricts", a_key_from_a_new_table("ON DELETE RESTRICT"), "added gains FOREIGN KEY"),
        case("new-table-takes-no-action", a_key_from_a_new_table(""), "added gains FOREIGN KEY"),
        case("new-table-sets-default", a_key_from_a_new_table("ON DELETE SET DEFAULT"), "added gains FOREIGN KEY"),
        case("new-column-restricts", a_key_from_a_new_column("ON DELETE RESTRICT"), "scratch gains FOREIGN KEY"),
        case("new-column-takes-no-action", a_key_from_a_new_column(""), "scratch gains FOREIGN KEY"),
        case("new-column-sets-default", a_key_from_a_new_column("ON DELETE SET DEFAULT"), "scratch gains FOREIGN KEY"),
    ],
)
def test_a_step_that_takes_something_away_is_named(
    empty_database: ScratchDatabase, step: str, named: Sequence[str]
) -> None:
    found = "\n".join(taken_by(step))

    assert [fragment for fragment in named if fragment not in found] == []


@pytest.mark.parametrize(
    "step",
    [
        pytest.param("CREATE TABLE added (id integer PRIMARY KEY)", id="adds-a-table"),
        pytest.param("ALTER TABLE scratch ADD COLUMN extra text", id="adds-a-nullable-column"),
        pytest.param("ALTER TABLE scratch ADD COLUMN extra text NOT NULL DEFAULT 'x'", id="adds-a-defaulted-column"),
        pytest.param("ALTER TABLE scratch ALTER COLUMN kept DROP NOT NULL", id="lets-a-column-hold-null"),
        pytest.param("ALTER TABLE scratch ALTER COLUMN name SET DEFAULT 'y'", id="gives-a-column-a-default"),
        pytest.param(
            "ALTER TABLE scratch ALTER COLUMN id ADD GENERATED BY DEFAULT AS IDENTITY",
            id="makes-a-column-an-identity-by-default",
        ),
        pytest.param(
            "ALTER TABLE scratch ADD COLUMN mode text NOT NULL DEFAULT 'a', ADD CHECK (mode IN ('a', 'b'))",
            id="adds-a-defaulted-column-its-check-holds",
        ),
        pytest.param(
            "ALTER TABLE scratch ADD COLUMN mode text, ADD CHECK (mode IN ('a', 'b'))",
            id="adds-a-nullable-column-with-a-check",
        ),
        pytest.param(
            "ALTER TABLE scratch ADD COLUMN owner integer REFERENCES other (id) ON DELETE CASCADE",
            id="adds-a-nullable-column-with-a-cascading-key",
        ),
        pytest.param("CREATE INDEX scratch_name ON scratch (name)", id="adds-a-plain-index"),
        pytest.param("DROP INDEX plain", id="drops-a-plain-index"),
        pytest.param("ALTER TABLE scratch DROP CONSTRAINT scratch_status_is_known", id="drops-a-check"),
        pytest.param(
            "ALTER TABLE scratch RENAME CONSTRAINT scratch_status_is_known TO renamed", id="renames-a-constraint"
        ),
        pytest.param(a_key_from_a_new_table("ON DELETE CASCADE"), id="new-table-cascades"),
        pytest.param(a_key_from_a_new_table("ON DELETE SET NULL"), id="new-table-sets-null"),
        pytest.param(a_key_from_a_new_column("ON DELETE SET NULL"), id="new-column-sets-null"),
        pytest.param(
            "CREATE TABLE parent (id integer PRIMARY KEY); "
            "CREATE TABLE child (id integer REFERENCES parent (id) ON DELETE RESTRICT)",
            id="restricts-a-table-of-the-same-step",
        ),
    ],
)
def test_a_step_that_only_expands_takes_nothing_away(empty_database: ScratchDatabase, step: str) -> None:
    assert taken_by(step) == []


def taken_by(step: str) -> list[str]:
    with database_engine(read_database_settings()) as engine, engine.begin() as connection:
        for statement in SCHEMA_BEFORE:
            connection.exec_driver_sql(statement)
        before = catalog(connection)
        connection.exec_driver_sql(step)
        return taken_away(before, catalog(connection))


TABLE: Final = ("CREATE TABLE added (first integer, second integer)",)
DROP_FIRST: Final = "ALTER TABLE added DROP COLUMN first"
DROP_SECOND: Final = "ALTER TABLE added DROP COLUMN second"
# Writes the floor's current value again.
RESTATE_THE_FLOOR: Final = "UPDATE release_floor SET revision = revision"
MOVE_THE_FLOOR_TO_THE_SECOND: Final = "UPDATE release_floor SET revision = 'later_2'"


@pytest.mark.parametrize(
    ("revisions", "reported"),
    [
        pytest.param([TABLE], [], id="an-expanding-step-writes-nothing"),
        pytest.param([TABLE, (DROP_FIRST, MOVE_THE_FLOOR_TO_THE_SECOND)], [], id="a-contraction-raises-the-floor"),
        pytest.param([TABLE, (DROP_FIRST, RESTATE_THE_FLOOR)], [], id="a-contraction-writes-the-floor-again"),
        pytest.param(
            [TABLE, (DROP_FIRST, MOVE_THE_FLOOR_TO_THE_SECOND), (DROP_SECOND, MOVE_THE_FLOOR_TO_THE_SECOND)],
            [],
            id="a-second-contraction-writes-the-first-ones-floor-again",
        ),
        pytest.param([TABLE, (DROP_FIRST,)], ["later_2"], id="a-contraction-leaves-the-row-untouched"),
        pytest.param(
            [TABLE, (DROP_FIRST, MOVE_THE_FLOOR_TO_THE_SECOND), (DROP_SECOND,)],
            ["later_3"],
            id="a-contraction-relies-on-the-one-before-it",
        ),
        pytest.param(
            [TABLE, (DROP_FIRST, RESTATE_THE_FLOOR + " WHERE revision = 'none'")],
            ["later_2"],
            id="an-update-matches-no-row",
        ),
        pytest.param([("UPDATE release_floor SET revision = '0006'",)], ["later_1"], id="the-floor-goes-back"),
        pytest.param([("UPDATE release_floor SET revision = 'nope'",)], ["later_1"], id="the-floor-is-misspelt"),
        pytest.param([(MOVE_THE_FLOOR_TO_THE_SECOND,), ()], ["later_1"], id="the-floor-runs-ahead-of-its-step"),
        pytest.param([("DELETE FROM release_floor",)], ["later_1"], id="the-floor-row-is-deleted"),
        pytest.param([("DROP TABLE release_floor",)], ["later_1"], id="the-floor-table-is-dropped"),
    ],
)
def test_the_walk_reports_each_revision_that_breaks_the_floor_rule(
    empty_database: ScratchDatabase,
    tmp_path: Path,
    revisions: Sequence[Sequence[str]],
    reported: Sequence[str],
) -> None:
    problems = walk(with_later_revisions(tmp_path / "newer-release", *revisions))

    assert [problem.split()[0] for problem in problems] == reported


def test_boards_own_migrations_pass_the_walk(empty_database: ScratchDatabase) -> None:
    problems = walk(alembic_config())

    assert not problems, "\n".join(problems)
