"""Board's people routes composed by `board serve` over a migrated database, asked with the access token of the people
client: an export lists an account and withholds the session secrets, an erasure removes the account and every
session, and a refused call leaves the store as it was."""

import json
from functools import partial
from typing import TYPE_CHECKING, cast
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient
from webauth.ports import AccountKind

from board.config.settings import DATABASE_URL_SETTING
from tests.support.card import ASKED_BY, card
from tests.support.loopback import LOOPBACK_HOST
from tests.support.people import (
    ADMIN_SUBJECT,
    ASKED_ON,
    CARD_REPOSITORY,
    ID_TOKEN,
    PEOPLE_CLIENT_ID,
    REFRESH_TOKEN,
    Held,
    ask,
    card_hash,
    erase,
    held,
    people_token,
    read_export,
    seed_account,
    seed_card,
)
from tests.support.serve import serve_and_run
from tests.support.sign_in import (
    ADMIN_GROUP,
    LOGIN_GROUP,
    MCP_CLIENT_ID,
    PUBLIC_ORIGIN,
    member_claims,
    sign_in,
)
from tests.support.stallable_proxy import stallable_proxy

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastapi import FastAPI
    from httpx2 import Response
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

PEOPLE_CLIENT_SETTING = "REALM_PEOPLE_CLIENT_ID"
PERSON = "subject-anna"
BYSTANDER = "subject-ben"
AGENT = "subject-head"
UNKNOWN = "subject-nobody"
LOCAL_ORIGIN = "http://127.0.0.1:8000"
BROWSER = {"Accept": "application/json"}

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


@pytest.fixture(autouse=True)
def people_client(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(PEOPLE_CLIENT_SETTING, PEOPLE_CLIENT_ID)


def asked(
    build_directory: Path, issuer: FakeIssuer, body: Callable[[TestClient], None], origin: str = PUBLIC_ORIGIN
) -> None:
    """`board serve` over the environment, with `body` asking its running app through a client of `origin`."""

    def ask_the_app(app: FastAPI) -> None:
        with TestClient(app, base_url=origin, follow_redirects=False) as client:
            body(client)

    serve_and_run(build_directory, issuer, ask_the_app)


def signed_in_admin(client: TestClient, issuer: FakeIssuer, stored: ScratchDatabase) -> Held:
    """The store as the admin's browser sign-in leaves it."""
    sign_in(client, issuer, ADMIN_SUBJECT, member_claims(groups=(ADMIN_GROUP,), username="olga"))
    return held(stored)


def counted(
    subject: str, *, dry_run: bool, sessions: int, accounts: int, cards: int = 0, kept_by_others: int = 0
) -> dict[str, object]:
    return {
        "people_erasure": 1,
        "app": "board",
        "subject": subject,
        "dry_run": dry_run,
        "kinds": [
            {"kind": "session", "count": sessions},
            {"kind": "account", "count": accounts},
            {"kind": "card", "count": cards},
        ],
        "affects_others": [{"kind": "card", "count": kept_by_others, "action": "delete"}] if kept_by_others else [],
    }


@pytest.fixture
def kind() -> AccountKind:
    return AccountKind.PERSON


@pytest.fixture
def stored(migrated_database: ScratchDatabase, kind: AccountKind) -> ScratchDatabase:
    """The person, of `kind`, with two sessions, and a bystander with one."""
    seed_account(migrated_database, PERSON, kind=kind, sessions=2)
    seed_account(migrated_database, BYSTANDER, sessions=1)
    return migrated_database


@pytest.mark.parametrize("kind", list(AccountKind), ids=lambda kind: kind.value)
def test_an_erasure_counts_in_a_dry_run_removes_the_account_and_every_session_and_a_second_dry_run_reads_zero(
    stored: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    token = people_token(issuer)
    before = held(stored)
    answers: list[Response] = []
    held_after_the_dry_run: list[Held] = []

    def erasing(client: TestClient) -> None:
        answers.append(erase(client, PERSON, token, dry_run=True))
        held_after_the_dry_run.append(held(stored))
        answers.extend([erase(client, PERSON, token), erase(client, PERSON, token, dry_run=True)])

    asked(build_directory, issuer, erasing)

    assert [(answer.status_code, answer.json()) for answer in answers] == [
        (200, counted(PERSON, dry_run=True, sessions=2, accounts=1)),
        (200, counted(PERSON, dry_run=False, sessions=2, accounts=1)),
        (200, counted(PERSON, dry_run=True, sessions=0, accounts=0)),
    ]
    assert held_after_the_dry_run == [before]
    assert held(stored) == (
        [row for row in before[0] if row[0] == BYSTANDER],
        [row for row in before[1] if row[1] == BYSTANDER],
        [],
    )


@pytest.fixture
def with_cards(stored: ScratchDatabase) -> ScratchDatabase:
    """The agent account `AGENT`, which asked three cards: one naming the person as a listener and the bystander, one
    naming the person as concerned, and one naming the bystander alone."""
    seed_account(stored, AGENT, kind=AccountKind.AGENT)
    seed_card(stored, AGENT, item=1, listeners=[PERSON, BYSTANDER])
    seed_card(stored, AGENT, item=2, concerned=[PERSON])
    seed_card(stored, AGENT, item=3, listeners=[BYSTANDER])
    return stored


def test_an_erasure_deletes_every_card_naming_the_person_counts_it_and_a_second_dry_run_reads_zero(
    with_cards: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    token = people_token(issuer)
    before = held(with_cards)
    answers: list[Response] = []
    held_after_the_dry_run: list[Held] = []

    def erasing(client: TestClient) -> None:
        answers.append(erase(client, PERSON, token, dry_run=True))
        held_after_the_dry_run.append(held(with_cards))
        answers.extend([erase(client, PERSON, token), erase(client, PERSON, token, dry_run=True)])

    asked(build_directory, issuer, erasing)

    assert [(answer.status_code, answer.json()) for answer in answers] == [
        (200, counted(PERSON, dry_run=True, sessions=2, accounts=1, cards=2, kept_by_others=2)),
        (200, counted(PERSON, dry_run=False, sessions=2, accounts=1, cards=2, kept_by_others=2)),
        (200, counted(PERSON, dry_run=True, sessions=0, accounts=0)),
    ]
    assert held_after_the_dry_run == [before]
    assert held(with_cards)[2] == [(3, AGENT)]


def test_an_erasure_of_an_agent_account_deletes_every_card_it_asked_and_then_the_account(
    with_cards: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    token = people_token(issuer)
    before = held(with_cards)
    answers: list[Response] = []
    held_after_the_dry_run: list[Held] = []

    def erasing(client: TestClient) -> None:
        answers.append(erase(client, AGENT, token, dry_run=True))
        held_after_the_dry_run.append(held(with_cards))
        answers.extend([erase(client, AGENT, token), erase(client, AGENT, token, dry_run=True)])

    asked(build_directory, issuer, erasing)

    assert [(answer.status_code, answer.json()) for answer in answers] == [
        (200, counted(AGENT, dry_run=True, sessions=0, accounts=1, cards=3)),
        (200, counted(AGENT, dry_run=False, sessions=0, accounts=1, cards=3)),
        (200, counted(AGENT, dry_run=True, sessions=0, accounts=0)),
    ]
    assert held_after_the_dry_run == [before]
    assert held(with_cards)[2] == []
    assert AGENT not in [account_id for account_id, *_ in held(with_cards)[0]]


def test_an_export_lists_the_cards_naming_the_person_and_withholds_the_other_people_they_name(
    with_cards: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    answers: list[Response] = []

    asked(build_directory, issuer, lambda client: answers.append(ask(client, PERSON, people_token(issuer))))

    [answer] = answers
    _, text, document = read_export(answer.content)
    data = cast("dict[str, list[dict[str, object]]]", document["data"])
    assert [(card["item"], card["as_listener"], card["as_concerned"], card["as_asker"]) for card in data["cards"]] == [
        (1, True, False, False),
        (2, False, True, False),
    ]
    assert {"kind": "card_people", "count": 3, "reason": "others"} in cast(
        "list[dict[str, object]]", document["withheld"]
    )
    assert BYSTANDER not in text
    assert AGENT not in text


def test_an_export_of_an_account_lists_every_card_it_asked_as_sent_and_withholds_the_people_they_name(
    with_cards: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    answers: list[Response] = []

    asked(build_directory, issuer, lambda client: answers.append(ask(client, AGENT, people_token(issuer))))

    [answer] = answers
    _, text, document = read_export(answer.content)
    data = cast("dict[str, list[dict[str, object]]]", document["data"])
    assert [(card["item"], card["as_asker"], card["as_listener"], card["as_concerned"]) for card in data["cards"]] == [
        (1, True, False, False),
        (2, True, False, False),
        (3, True, False, False),
    ]
    assert {key: value for key, value in data["cards"][0].items() if key != "received_at"} == {
        "repository": CARD_REPOSITORY,
        "item": 1,
        "card_hash": card_hash(1),
        "asked_by": ASKED_BY,
        "asked_on": ASKED_ON,
        "card": card(),
        "as_asker": True,
        "as_listener": False,
        "as_concerned": False,
    }
    assert {"kind": "card_people", "count": 4, "reason": "others"} in cast(
        "list[dict[str, object]]", document["withheld"]
    )
    assert PERSON not in text
    assert BYSTANDER not in text


@pytest.mark.parametrize("kind", list(AccountKind), ids=lambda kind: kind.value)
def test_an_export_lists_the_account_and_withholds_the_session_secrets(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, kind: AccountKind
) -> None:
    seed_account(migrated_database, PERSON, kind=kind, sessions=2)
    answers: list[Response] = []

    asked(build_directory, issuer, lambda client: answers.append(ask(client, PERSON, people_token(issuer))))

    [answer] = answers
    members, text, document = read_export(answer.content)
    data = cast("dict[str, object]", document["data"])
    assert (answer.status_code, members, document["subject"]) == (200, ["export.json"], PERSON)
    assert data["account"] == {"username": "anna", "role": "user", "kind": kind.value}
    assert len(cast("list[object]", data["sessions"])) == 2
    assert document["withheld"] == [
        {"kind": "session_id", "count": 2, "reason": "secret"},
        {"kind": "refresh_token", "count": 1, "reason": "secret"},
        {"kind": "id_token", "count": 1, "reason": "secret"},
    ]
    assert REFRESH_TOKEN not in text
    assert ID_TOKEN not in text


def test_an_unknown_subject_exports_nothing_counts_zero_and_creates_no_account(
    stored: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    token = people_token(issuer)
    before = held(stored)
    answers: list[Response] = []

    def asking(client: TestClient) -> None:
        answers.extend(
            [ask(client, UNKNOWN, token), erase(client, UNKNOWN, token, dry_run=True), erase(client, UNKNOWN, token)]
        )

    asked(build_directory, issuer, asking)

    exported, dry_run, erased = answers
    assert read_export(exported.content)[2]["data"] == {}
    assert read_export(exported.content)[2]["withheld"] == []
    assert dry_run.json() == counted(UNKNOWN, dry_run=True, sessions=0, accounts=0)
    assert erased.json() == counted(UNKNOWN, dry_run=False, sessions=0, accounts=0)
    assert held(stored) == before


def no_credential(_issuer: FakeIssuer) -> None:
    return None


def not_a_token(_issuer: FakeIssuer) -> str:
    return "not-a-token"


@pytest.mark.parametrize(
    ("token_of", "status"),
    [
        pytest.param(no_credential, 401, id="no-credential"),
        pytest.param(not_a_token, 401, id="a-wrong-token"),
        pytest.param(partial(people_token, claims={"azp": MCP_CLIENT_ID}), 401, id="another-client"),
        pytest.param(partial(people_token, claims={"aud": "account"}), 401, id="another-audience"),
        pytest.param(partial(people_token, claims={"iss": "https://other.example/realms/x"}), 401, id="another-issuer"),
        pytest.param(partial(people_token, claims={"exp": 1}), 401, id="an-expired-token"),
        pytest.param(partial(people_token, header={"typ": "JWT"}), 401, id="not-an-access-token-type"),
        pytest.param(
            partial(people_token, claims={"groups": [LOGIN_GROUP]}), 403, id="a-member-outside-the-admin-group"
        ),
    ],
)
def test_a_refused_call_answers_its_status_and_leaves_the_store_untouched(
    stored: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    token_of: Callable[[FakeIssuer], str | None],
    status: int,
) -> None:
    token = token_of(issuer)
    before = held(stored)
    answers: list[Response] = []

    def asking(client: TestClient) -> None:
        answers.extend(
            [ask(client, PERSON, token), erase(client, PERSON, token, dry_run=True), erase(client, PERSON, token)]
        )

    asked(build_directory, issuer, asking)

    assert [answer.status_code for answer in answers] == [status] * 3
    assert held(stored) == before


def test_an_admin_of_a_subgroup_of_the_admin_group_is_admitted(
    stored: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    answers: list[Response] = []
    token = people_token(issuer, {"groups": [f"{ADMIN_GROUP}/auditors"]})

    asked(build_directory, issuer, lambda client: answers.append(ask(client, PERSON, token)))

    assert [answer.status_code for answer in answers] == [200]


def test_an_admins_browser_session_without_a_token_is_refused_and_leaves_the_store_untouched(
    stored: ScratchDatabase, build_directory: Path, issuer: FakeIssuer
) -> None:
    answers: list[Response] = []
    held_after_the_sign_in: list[Held] = []

    def asking(client: TestClient) -> None:
        held_after_the_sign_in.append(signed_in_admin(client, issuer, stored))
        answers.extend([ask(client, PERSON, headers=BROWSER), erase(client, PERSON, headers=BROWSER)])

    asked(build_directory, issuer, asking)

    assert [answer.status_code for answer in answers] == [401, 401]
    assert held(stored) == held_after_the_sign_in[0]
    assert ADMIN_SUBJECT in [account_id for account_id, *_ in held(stored)[0]]


@pytest.mark.parametrize("setting", [None, ""], ids=["unset", "empty"])
def test_without_the_people_client_neither_route_exists_for_a_signed_in_admin(
    stored: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
    setting: str | None,
) -> None:
    if setting is None:
        monkeypatch.delenv(PEOPLE_CLIENT_SETTING)
    else:
        monkeypatch.setenv(PEOPLE_CLIENT_SETTING, setting)
    answers: list[Response] = []
    held_after_the_sign_in: list[Held] = []

    def asking(client: TestClient) -> None:
        held_after_the_sign_in.append(signed_in_admin(client, issuer, stored))
        from_the_page = {**BROWSER, "Origin": PUBLIC_ORIGIN}
        answers.extend(
            [
                ask(client, PERSON, headers=from_the_page),
                erase(client, PERSON, headers=from_the_page, dry_run=True),
                erase(client, PERSON, headers=from_the_page),
            ]
        )

    asked(build_directory, issuer, asking)

    assert [answer.status_code for answer in answers] == [404] * 3
    assert held(stored) == held_after_the_sign_in[0]


def test_the_routes_answer_over_a_plain_http_loopback_origin(
    stored: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BOARD_PUBLIC_ORIGIN", LOCAL_ORIGIN)
    answers: list[Response] = []

    asked(
        build_directory,
        issuer,
        lambda client: answers.append(erase(client, PERSON, people_token(issuer))),
        LOCAL_ORIGIN,
    )

    assert [answer.status_code for answer in answers] == [200]
    assert PERSON not in [account_id for account_id, *_ in held(stored)[0]]


def test_a_login_group_that_is_no_app_group_ends_the_start_naming_the_setting(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("REALM_LOGIN_GROUP", "/team")
    monkeypatch.setenv("REALM_ADMIN_GROUP", "/team/admin")
    capsys.readouterr()

    with pytest.raises(SystemExit) as refusal:
        serve_and_run(build_directory, issuer, lambda _app: None)

    assert refusal.value.code == 1
    assert [line.split(" is refused: ")[0] for line in capsys.readouterr().err.splitlines()] == ["REALM_LOGIN_GROUP"]


@pytest.mark.parametrize(
    "call",
    [
        pytest.param(ask, id="an-export"),
        pytest.param(partial(erase, dry_run=True), id="a-dry-run"),
        pytest.param(erase, id="an-erasure"),
    ],
)
def test_a_database_that_cannot_be_reached_answers_503_and_changes_nothing(
    stored: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    monkeypatch: pytest.MonkeyPatch,
    call: Callable[..., Response],
) -> None:
    token = people_token(issuer)
    before = held(stored)
    answers: list[Response] = []
    url = urlsplit(stored.url)
    with stallable_proxy((cast("str", url.hostname), cast("int", url.port))) as proxy:
        monkeypatch.setenv(
            DATABASE_URL_SETTING, url._replace(netloc=f"{url.username}@{LOOPBACK_HOST}:{proxy.port}").geturl()
        )

        def asking(client: TestClient) -> None:
            proxy.close()
            answers.append(call(client, PERSON, token))

        asked(build_directory, issuer, asking)

    assert [answer.status_code for answer in answers] == [503]
    assert held(stored) == before


def test_no_log_line_names_the_subject_the_caller_or_the_token(
    stored: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, capsys: pytest.CaptureFixture[str]
) -> None:
    token = people_token(issuer)
    capsys.readouterr()

    def asking(client: TestClient) -> None:
        ask(client, PERSON, token)
        erase(client, PERSON, token, dry_run=True)
        erase(client, PERSON, token)

    asked(build_directory, issuer, asking)

    output = capsys.readouterr().out
    events = {json.loads(line).get("event") for line in output.splitlines()}
    assert {"people_export.ended", "people_erasure.ended"} <= events
    for named in (PERSON, ADMIN_SUBJECT, token):
        assert named not in output
