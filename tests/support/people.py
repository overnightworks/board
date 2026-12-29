"""Asking Board for a person's export or erasure the way platform's people command does: with the access token of the
people client from an admin of the realm, on the app `board serve` composes."""

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb
from webauth.people import PEOPLE_PATH_PREFIX
from webauth.ports import AccountKind

from board.config.settings import REALM_PREFIX, read_database_settings, setting_name
from board.host.sign_in import SESSION_LIFETIME_SECONDS
from board.store.centre import open_centre_book
from board.store.postgres import database_engine
from tests.support.access_token import access_token
from tests.support.card import ASKED_BY, ASKED_ON, CARD_REPOSITORY, card
from tests.support.object_store import in_memory_object_store
from tests.support.serve import serve_and_run
from tests.support.sign_in import ADMIN_GROUP, CLIENT_ID, PUBLIC_ORIGIN

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from pathlib import Path

    from agents.turn import JsonObject
    from fastapi import FastAPI
    from httpx2 import Client, Response
    from psycopg.rows import TupleRow
    from webauth.testing import FakeIssuer

    from board.config.settings import ObjectStoreSettings
    from board.store.object_store import ObjectStore
    from tests.support.scratch_database import ScratchDatabase

PEOPLE_CLIENT_ID = "platform-people"
PEOPLE_CLIENT_SETTING = setting_name("people_client_id", REALM_PREFIX)
ADMIN_SUBJECT = "admin-olga"
PERSON = "subject-anna"
AGENT = "subject-head"
REFRESH_TOKEN = "refresh-token-of-anna"
ID_TOKEN = "id-token-of-anna"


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


def asked(
    build_directory: Path,
    issuer: FakeIssuer,
    body: Callable[[TestClient], None],
    origin: str = PUBLIC_ORIGIN,
    *,
    raise_server_exceptions: bool = True,
    object_store: Callable[[ObjectStoreSettings], ObjectStore] = in_memory_object_store,
) -> None:
    """`board serve` over the environment, with `body` asking its running app through a client of `origin`; the app
    keeps people's files in the bucket `object_store` builds."""

    def ask_the_app(app: FastAPI) -> None:
        with TestClient(
            app, base_url=origin, follow_redirects=False, raise_server_exceptions=raise_server_exceptions
        ) as client:
            body(client)

    serve_and_run(build_directory, issuer, ask_the_app, object_store=object_store)


def read_export(content: bytes) -> tuple[list[str], str, dict[str, object]]:
    """The names of the archive's members, the text of its `export.json`, and that text parsed."""
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        text = archive.read("export.json").decode()
        return archive.namelist(), text, json.loads(text)


def ask(
    client: Client, subject: str, token: str | None = None, *, headers: Mapping[str, str] | None = None
) -> Response:
    """The export route, with `token` as the bearer credential when there is one."""
    return client.get(export_path(subject), headers={**bearer(token), **(headers or {})})


def erase(
    client: Client,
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


def export_dry_run_and_erasure(client: Client, subject: str, token: str | None) -> list[Response]:
    """What both people routes answer about `subject`, asked in the order an erasure is prepared in."""
    return [ask(client, subject, token), erase(client, subject, token, dry_run=True), erase(client, subject, token)]


def counted(
    subject: str,
    *,
    dry_run: bool,
    sessions: int,
    accounts: int,
    cards: int = 0,
    card_reports: int = 0,
    attachments: int = 0,
    kept_by_others: int = 0,
    reports_kept_by_others: int = 0,
    admissions: int = 0,
    ended_calls: int = 0,
    book_entries: int = 0,
    seats: int = 0,
    invitations: int = 0,
    stays: int = 0,
) -> dict[str, object]:
    """The body of an erasure of `subject` that counts each kind, as the people contract lists them: `kinds` always in
    full, `affects_others` only the kinds that are not zero."""
    others = [
        {"kind": kind, "count": count, "action": action}
        for kind, count, action in (
            ("card", kept_by_others, "delete"),
            ("card_report", reports_kept_by_others, "delete"),
            ("invitation", invitations, "end"),
            ("stay", stays, "end"),
        )
        if count
    ]
    return {
        "people_erasure": 1,
        "app": "board",
        "subject": subject,
        "dry_run": dry_run,
        "kinds": [
            {"kind": kind, "count": count}
            for kind, count in (
                ("session", sessions),
                ("account", accounts),
                ("card", cards),
                ("card_report", card_reports),
                ("attachment", attachments),
                ("admission", admissions),
                ("ended_call", ended_calls),
                ("book_entry", book_entries),
                ("seat", seats),
            )
        ],
        "affects_others": others,
    }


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


def a_person_past_the_end_of_the_session(database: ScratchDatabase, subject: str) -> None:
    """The account `subject` whose one session ended an hour ago."""
    now = datetime.now(UTC)
    seed_account(
        database, subject, sessions=1, created_at=now - timedelta(hours=2), expires_at=now - timedelta(hours=1)
    )


def seed_attachment(
    database: ScratchDatabase,
    account_id: str,
    digest: str,
    *,
    size: int = 1,
    uploaded_at: datetime | None = None,
) -> None:
    """The row of the file `digest` of the account `account_id`, a WebM video of `size` bytes."""
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO attachments (account_id, digest, media_type, bytes, uploaded_at)"
            " VALUES (%s, %s, 'video/webm', %s, %s)",
            [account_id, digest, size, uploaded_at or datetime.now(UTC)],
        )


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
    kept: JsonObject | None = None,
    repository: str = CARD_REPOSITORY,
) -> None:
    """The card `kept` (by default `card()`) of `repository`'s item `item`, asked by the account `account_id`, naming
    `listeners` and `concerned`; the item makes its hash."""
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO cards (repository, item, card_hash, asked_by, asked_on, card, account_id, listeners,"
            " concerned) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [
                repository,
                item,
                card_hash(item),
                ASKED_BY,
                ASKED_ON,
                Jsonb(card() if kept is None else kept),
                account_id,
                list(listeners),
                list(concerned),
            ],
        )


def seed_report(
    database: ScratchDatabase,
    account_id: str,
    *,
    listeners: Sequence[str] = (),
    concerned: Sequence[str] = (),
    incomplete: Sequence[JsonObject] = (),
    reported_at: datetime | None = None,
    steps: Sequence[JsonObject] | None = None,
    steps_reported_at: datetime | None = None,
) -> None:
    """The report of the account `account_id`, which could not cover `incomplete`, naming `listeners` and
    `concerned`. It holds `steps`, when given, under the time `steps_reported_at`, by default the report's own."""
    made_at = reported_at or datetime.now(UTC)
    with database.connect() as connection:
        connection.execute(
            "INSERT INTO card_reports (account_id, reported_at, incomplete, listeners, concerned, steps,"
            " steps_reported_at) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            [
                account_id,
                made_at,
                Jsonb(list(incomplete)),
                list(listeners),
                list(concerned),
                None if steps is None else Jsonb(list(steps)),
                None if steps is None else steps_reported_at or made_at,
            ],
        )


def reports_held(database: ScratchDatabase) -> list[TupleRow]:
    """The reports the database holds, as rows of their account, time, gaps, listeners and concerned."""
    return database.rows(
        "SELECT account_id, reported_at, incomplete, listeners, concerned FROM card_reports ORDER BY account_id"
    )


def steps_held(database: ScratchDatabase) -> list[TupleRow]:
    """The steps each report holds and the time they came with, as rows of their account."""
    return database.rows("SELECT account_id, steps, steps_reported_at FROM card_reports ORDER BY account_id")


def seat_account(
    account_id: str,
    *,
    owner: str,
    generation: str = "stay-1",
    name: str = "Mozart",
    keep_days: int | None = None,
    admitted: Collection[str] = (),
) -> None:
    """The seat at the centre of the account `account_id` for the stay of `generation`, with the `admitted` people
    admitted to the stay, written as the app writes it: through the book's port, under the entry's lock. The account,
    its `owner` and the admitted people exist."""
    with database_engine(read_database_settings()) as engine, open_centre_book(engine) as book:
        book.entries([account_id])
        book.seat(account_id, generation=generation, owner=owner, name=name, keep_days=keep_days)
        if admitted:
            book.admit(account_id, admitted)


type Held = tuple[list[TupleRow], list[TupleRow], list[TupleRow], list[TupleRow], list[TupleRow], list[TupleRow]]


def held(database: ScratchDatabase) -> Held:
    """The accounts, the sessions, the cards (by item and asking account), the book's rows (by agent, epoch and the
    three accounts a row names), the seats (by agent, owner and generation) and the admissions (by agent and person)
    the database holds, as rows."""
    return (
        database.rows("SELECT id, username, role, kind FROM accounts ORDER BY id"),
        database.rows("SELECT id_hash, account_id FROM sessions ORDER BY id_hash"),
        database.rows("SELECT item, account_id FROM cards ORDER BY item"),
        database.rows(
            "SELECT agent_account_id, epoch, invitation_owner_id, invitation_inviter_id, ended_inviter_id"
            " FROM centre_book ORDER BY agent_account_id"
        ),
        database.rows("SELECT account_id, owner_account_id, generation FROM centre_seats ORDER BY account_id"),
        database.rows(
            "SELECT agent_account_id, person_account_id FROM centre_admissions"
            " ORDER BY agent_account_id, person_account_id"
        ),
    )
