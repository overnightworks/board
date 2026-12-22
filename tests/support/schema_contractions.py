"""Board's schema as Postgres' own catalog holds it: what a migration takes away from the release before it, read before
and after the step, the walk over a migration chain that holds every such step to writing the release floor, and the
CHECK constraints two schemas do not hold alike."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from alembic.script import ScriptDirectory
from sqlalchemy import text

from board.config.settings import read_database_settings
from board.store.postgres import database_engine
from tests.support.migrations import floor_row, upgrade_database

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

    from alembic.config import Config
    from sqlalchemy import Connection

# NOT NULL is read from `pg_attribute`: only Postgres 18 lists it among the constraints.
COLUMNS: Final = text("""
    SELECT c.relname AS table_name, a.attname AS column_name,
           format_type(a.atttypid, a.atttypmod) || a.attgenerated::text
               || CASE a.attidentity WHEN 'a' THEN ' always identity' ELSE '' END AS type_name,
           coalesce(pg_get_expr(d.adbin, d.adrelid), nullif(a.attidentity::text, '')) AS server_default,
           a.attnotnull AS required
    FROM pg_attribute a
    JOIN pg_class c ON c.oid = a.attrelid
    LEFT JOIN pg_attrdef d ON (d.adrelid, d.adnum) = (a.attrelid, a.attnum)
    WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND a.attnum > 0 AND NOT a.attisdropped
""")
# The constraints, and the unique indexes that belong to none, with the columns they touch. `holds_rows_of` names the
# table whose rows a foreign key keeps from being deleted. Only a constraint has a `constraint_name`.
RULES: Final = text("""
    SELECT c.relname AS table_name, k.conname::text AS constraint_name, pg_get_constraintdef(k.oid) AS definition,
           k.contype::text AS kind,
           ARRAY(SELECT a.attname::text FROM pg_attribute a
                 WHERE a.attrelid = k.conrelid AND a.attnum = ANY (k.conkey) ORDER BY 1) AS column_names,
           CASE WHEN k.confdeltype NOT IN ('c', 'n') THEN f.relname END AS holds_rows_of
    FROM pg_constraint k
    JOIN pg_class c ON c.oid = k.conrelid
    LEFT JOIN pg_class f ON f.oid = k.confrelid AND k.contype = 'f'
    WHERE c.relnamespace = 'public'::regnamespace AND k.contype <> 'n'
    UNION ALL
    SELECT c.relname, NULL, regexp_replace(pg_get_indexdef(i.indexrelid), '^.* USING ', 'UNIQUE INDEX '), 'u',
           ARRAY(SELECT DISTINCT a.attname::text FROM pg_depend p
                 JOIN pg_attribute a ON (a.attrelid, a.attnum) = (p.refobjid, p.refobjsubid)
                 WHERE p.objid = i.indexrelid AND p.refobjid = i.indrelid ORDER BY 1),
           NULL
    FROM pg_index i
    JOIN pg_class c ON c.oid = i.indrelid
    WHERE c.relnamespace = 'public'::regnamespace AND i.indisunique
      AND NOT EXISTS (SELECT FROM pg_constraint k WHERE k.conindid = i.indexrelid AND k.contype IN ('p', 'u', 'x'))
""")


# What the walk tells the author of a step to add.
DECLARATION: Final = "op.execute(\"UPDATE release_floor SET revision = '<revision>'\")"


@dataclass(frozen=True)
class Column:
    type_name: str
    server_default: str | None
    required: bool


@dataclass(frozen=True)
class Rule:
    table: str
    definition: str
    # `pg_constraint.contype`; a unique index is `u`.
    kind: str
    columns: tuple[str, ...]
    holds_rows_of: str | None


@dataclass(frozen=True)
class Catalog:
    columns: Mapping[tuple[str, str], Column]
    rules: frozenset[Rule]
    # The condition of each CHECK as Postgres prints it, by table and constraint name.
    checks: Mapping[tuple[str, str], str]


def catalog(connection: Connection) -> Catalog:
    columns = {
        (row.table_name, row.column_name): Column(row.type_name, row.server_default, row.required)
        for row in connection.execute(COLUMNS)
    }
    rows = connection.execute(RULES).all()
    rules = frozenset(
        Rule(row.table_name, row.definition, row.kind, tuple(row.column_names), row.holds_rows_of) for row in rows
    )
    checks = {(row.table_name, row.constraint_name): row.definition for row in rows if row.kind == "c"}
    return Catalog(columns, rules, checks)


def checks_apart(migrated: Catalog, described: Catalog) -> list[str]:
    """One line for each CHECK, named by table and constraint, that the migrated database and the database made from
    `schema.py` do not hold alike."""
    return [
        f"{table}.{name}: the migrations have {migrated.checks.get((table, name), 'no such CHECK')}, "
        f"schema.py has {described.checks.get((table, name), 'no such CHECK')}"
        for table, name in sorted(migrated.checks.keys() | described.checks.keys())
        if migrated.checks.get((table, name)) != described.checks.get((table, name))
    ]


def taken_away(before: Catalog, after: Catalog) -> list[str]:
    """Each thing the release before may use that is gone or tighter in `after`, measured against what existed in
    `before`."""
    return sorted(
        [
            *_columns_gone_or_changed(before, after),
            *_columns_newly_required(before, after),
            *_rules_lost_or_gained(before, after),
        ]
    )


def _columns_gone_or_changed(before: Catalog, after: Catalog) -> Iterator[str]:
    for (table, name), old in before.columns.items():
        new = after.columns.get((table, name))
        if new is None:
            yield f"{table}.{name} is dropped or renamed"
            continue
        if new.type_name != old.type_name:
            yield f"{table}.{name} changes its type"
        if old.server_default is not None and new.server_default != old.server_default:
            yield f"{table}.{name} loses or changes its server default"


def _columns_newly_required(before: Catalog, after: Catalog) -> Iterator[str]:
    old_tables = {table for table, _ in before.columns}
    for (table, name), new in after.columns.items():
        if not new.required:
            continue
        old = before.columns.get((table, name))
        if old is None:
            if table in old_tables and new.server_default is None:
                yield f"{table}.{name} is new and NOT NULL without a default"
        elif not old.required:
            yield f"{table}.{name} becomes NOT NULL"


def _rules_lost_or_gained(before: Catalog, after: Catalog) -> Iterator[str]:
    old_tables = {table for table, _ in before.columns}
    # A check the older release already met binds it no more once it is gone.
    yield from (f"{rule.table} loses {rule.definition}" for rule in before.rules - after.rules if rule.kind != "c")
    for rule in after.rules - before.rules:
        if any((rule.table, name) in before.columns for name in rule.columns) or rule.holds_rows_of in old_tables:
            yield f"{rule.table} gains {rule.definition}"


def walk(config: Config) -> list[str]:
    """Upgrades the empty database the environment names through `config`'s chain, one revision per transaction, and
    answers one line, which begins with the revision, for each way a step after the floor exists breaks its rule: one
    that takes something away writes the floor row, the floor stays between where it was and the step's own revision,
    and its row stays."""
    chain = [script.revision for script in ScriptDirectory.from_config(config).walk_revisions()][::-1]
    problems: list[str] = []
    with database_engine(read_database_settings()) as engine:
        for position, revision in enumerate(chain):
            with engine.connect() as connection:
                before, floor_before = catalog(connection), floor_row(connection)
            upgrade_database(revision, config=config)
            if floor_before is None:
                continue
            with engine.connect() as connection:
                taken, floor_after = taken_away(before, catalog(connection)), floor_row(connection)
            if floor_after is None:
                return [*problems, f"{revision} leaves no release floor row"]
            if taken and floor_after.written_by == floor_before.written_by:
                problems.append(
                    f"{revision} takes something away without writing the release floor: {'; '.join(taken)}. Add "
                    f"{DECLARATION} to its upgrade(), naming the oldest revision from which on every released image "
                    f"works on the new schema, never below the current floor {floor_before.revision!r}; "
                    "docs/ARCHITECTURE.md says how to choose it."
                )
            if floor_after.revision not in chain[chain.index(floor_before.revision) : position + 1]:
                return [
                    *problems,
                    f"{revision} leaves the release floor at {floor_after.revision!r}, which is no revision from "
                    f"{floor_before.revision!r} to {revision!r}",
                ]
    return problems
