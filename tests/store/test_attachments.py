"""The rows of the files Board keeps of an account, on Postgres: what the database refuses, what goes with an account and
what the read lists."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import psycopg
import pytest

from board.store.attachments import Attachment, attachments_of
from tests.support.people import AGENT, PERSON, seed_account, seed_attachment

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

DIGEST = "a" * 64
OTHER_DIGEST = "b" * 64


@pytest.fixture
def with_accounts(migrated_database: ScratchDatabase) -> ScratchDatabase:
    seed_account(migrated_database, PERSON)
    seed_account(migrated_database, AGENT)
    return migrated_database


def test_the_read_lists_the_accounts_own_rows_oldest_first(engine: Engine, with_accounts: ScratchDatabase) -> None:
    first = datetime(2026, 12, 1, tzinfo=UTC)
    later = first + timedelta(days=1)
    seed_attachment(with_accounts, PERSON, OTHER_DIGEST, size=2, uploaded_at=later)
    seed_attachment(with_accounts, PERSON, DIGEST, size=1, uploaded_at=first)
    seed_attachment(with_accounts, AGENT, DIGEST, size=3, uploaded_at=first)

    with engine.connect() as connection:
        rows = attachments_of(connection, PERSON)

    assert rows == (
        Attachment(DIGEST, "video/webm", 1, first),
        Attachment(OTHER_DIGEST, "video/webm", 2, later),
    )


def test_deleting_an_account_deletes_its_rows_and_no_other(with_accounts: ScratchDatabase) -> None:
    seed_attachment(with_accounts, PERSON, DIGEST)
    seed_attachment(with_accounts, AGENT, DIGEST)

    with with_accounts.connect() as connection:
        connection.execute("DELETE FROM accounts WHERE id = %s", [PERSON])

    assert with_accounts.rows("SELECT account_id FROM attachments") == [(AGENT,)]


@pytest.mark.parametrize(
    ("digest", "size"),
    [
        pytest.param("a" * 63, 1, id="a-short-digest"),
        pytest.param("A" * 64, 1, id="an-upper-case-digest"),
        pytest.param("g" * 64, 1, id="a-digest-that-is-no-hex"),
        pytest.param(DIGEST, 0, id="no-bytes"),
    ],
)
def test_the_database_refuses_a_row_that_names_no_file(
    with_accounts: ScratchDatabase, digest: str, size: int
) -> None:
    with pytest.raises(psycopg.errors.CheckViolation):
        seed_attachment(with_accounts, PERSON, digest, size=size)
