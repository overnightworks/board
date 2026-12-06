"""Asking Board for a person's export or erasure the way platform's people command does: with the access token of the
people client from an admin of the realm."""

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from psycopg.types.json import Jsonb
from webauth.people import PEOPLE_PATH_PREFIX
from webauth.ports import AccountKind

from board.host.sign_in import SESSION_LIFETIME_SECONDS
from tests.support.access_token import access_token
from tests.support.card import ASKED_BY, card
from tests.support.sign_in import ADMIN_GROUP, CLIENT_ID

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from fastapi.testclient import TestClient
    from httpx2 import Response
    from psycopg.rows import TupleRow
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

PEOPLE_CLIENT_ID = "platform-people"
ADMIN_SUBJECT = "admin-olga"
PERSON = "subject-anna"
AGENT = "subject-head"
REFRESH_TOKEN = "refresh-token-of-anna"  # noqa: S105 - a fixture value and no credential
ID_TOKEN = "id-token-of-anna"  # noqa: S105 - a fixture value and no credential


def people_token(issuer: FakeIssuer, claims: Mapping[str, object] | None = None) -> str:
    """The access token of the people client for Board, from a member of the admin group; `claims` replace its
    members."""
    return access_token(
        issuer,
        {
            "aud": CLIENT_ID,
            "sub": ADMIN_SUBJECT,
            "azp": PEOPLE_CLIENT_ID,
            "scope": "openid",
            "groups": [ADMIN_GROUP],
            **(claims or {}),
        },
    )


def export_path(subject: str) -> str:
    return f"{PEOPLE_PATH_PREFIX}{subject}/export"


def person_path(subject: str) -> str:
    return f"{PEOPLE_PATH_PREFIX}{subject}"


def bearer(token: str | None) -> dict[str, str]:
    return {} if token is None else {"Authorization": f"Bearer {token}"}


def read_export(content: bytes) -> tuple[list[str], str, dict[str, object]]:
    """The names of the archive's members, the text of its `export.json`, and that text parsed."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        text = archive.read("export.json").decode()
        return archive.namelist(), text, json.loads(text)


def ask(
    client: TestClient, subject: str, token: str | None = None, *, headers: Mapping[str, str] | None = None
) -> Response:
    """The export route, with `token` as the bearer credential when there is one."""
    return client.get(export_path(subject), headers={**bearer(token), **(headers or {})})


def erase(
    client: TestClient,
    subject: str,
    token: str | None = None,
    *,
    dry_run: bool = False,
    headers: Mapping[str, str] | None = None,
) -> Response:
    """The erasure route, which counts only when `dry_run`."""
    return client.delete(
        person_path(subject),
        params={"dry_run": "true"} if dry_run else None,
        headers={**bearer(token), **(headers or {})},
    )


def seed_account(
    database: ScratchDatabase,
    subject: str,
    *,
    kind: AccountKind = AccountKind.PERSON,
    sessions: int = 0,
    created_at: datetime | None = None,
    expires_at: datetime | None = None,
) -> None:
    """The account `subject` named `anna` and `sessions` sessions of it, the first holding a refresh token and an ID
    token. The sessions begin at `created_at`, by default now, and end at `expires_at`, by default one session
    lifetime later."""
    began = created_at or datetime.now(UTC)
    ends = expires_at or began + timedelta(seconds=SESSION_LIFETIME_SECONDS)
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO accounts (id, username, role, kind) VALUES (%s, 'anna', 'user', %s)", [subject, kind.value]
        )
        for number in range(sessions):
            connection.execute(
                "INSERT INTO sessions (id_hash, account_id, created_at, expires_at, refresh_token, id_token)"
                " VALUES (%s, %s, %s, %s, %s, %s)",
                [
                    f"{subject}-{number}",
                    subject,
                    began,
                    ends,
                    REFRESH_TOKEN if number == 0 else None,
                    ID_TOKEN if number == 0 else None,
                ],
            )


ASKED_ON = "2026-12-01"
CARD_REPOSITORY = "owner/a"


def card_hash(item: int) -> str:
    """The hash `seed_card` writes for the item `item`."""
    return f"sha256:{item}"


def seed_card(
    database: ScratchDatabase,
    account_id: str,
    *,
    item: int,
    listeners: Sequence[str] = (),
    concerned: Sequence[str] = (),
) -> None:
    """The card `card()` of the repository's item `item`, asked by the account `account_id`, naming `listeners` and
    `concerned`; the item makes its key."""
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO cards (repository, item, card_hash, asked_by, asked_on, card, account_id, listeners,"
            " concerned) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                CARD_REPOSITORY,
                item,
                card_hash(item),
                ASKED_BY,
                ASKED_ON,
                Jsonb(card()),
                account_id,
                list(listeners),
                list(concerned),
            ],
        )


def seat_account(database: ScratchDatabase, account_id: str, generation: str) -> None:
    """The seat at the centre of the account `account_id`, for the stay of `generation`."""
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO centre_seats (account_id, generation) VALUES (%s, %s)", [account_id, generation]
        )


type Held = tuple[list[TupleRow], list[TupleRow], list[TupleRow]]


def held(database: ScratchDatabase) -> Held:
    """The accounts, the sessions and the cards (by item and asking account) the database holds, as rows."""
    return (
        database.rows("SELECT id, username, role, kind FROM accounts ORDER BY id"),
        database.rows("SELECT id_hash, account_id FROM sessions ORDER BY id_hash"),
        database.rows("SELECT item, account_id FROM cards ORDER BY item"),
    )
