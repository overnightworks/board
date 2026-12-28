"""Board's `/mcp` composed by `board serve` over a migrated database: an admitted agent has an account of the kind
agent afterwards, a seated account reads the centre's window, which serves present, and asks it a card, which the
centre keeps once when the ask was told the whole present and, for an ask that carries a card hash, only under that
hash, and a refused caller or ask leaves the store as it was."""

import json
from datetime import date
from typing import TYPE_CHECKING, cast

import pytest
from aco.card_contract import AskArguments, CardContractError, ask_arguments_schema, card_hash
from agents.mcp_client.results import Relayed
from agents.member import (
    STANDING_URI,
    AnswerParties,
    CallMeta,
    Party,
    PartyKind,
    PlaceRef,
    PlaceWindow,
    RelayedCallRefusal,
    place_window_uri,
)
from agents.tools import ToolOutcome
from agents.turn import Principal

from board.config.settings import REDIS_URL_SETTING
from board.host.main import main, serve
from board.tool_contract import CARD_HASH_ARGUMENT, CARD_HASH_DIFFERS
from board.web.ask import no_call_meta_text
from board.web.centre import CENTRE
from tests.support.calling import everyone_agrees
from tests.support.card import ASKED_BY, CARD_TEXT, ask_arguments, card
from tests.support.mcp import (
    AGENT_OWNER,
    AGENT_SUBJECT,
    CONCERNED,
    LISTENER,
    card_asked,
    people_meta,
    post_to_loopback,
    resource_token,
    resources_listed_to,
    seat_the_agent,
    tool_called_by,
    tools_declared_to,
    window_read_by,
    written_of,
)
from tests.support.people import a_person_past_the_end_of_the_session, seed_account
from tests.support.serve import serve_on_loopback
from tests.support.sign_in import (
    AGENT_GROUP,
    ISSUER_URL,
    LOGIN_GROUP,
    MCP_CLIENT_ID,
    MCP_GROUP,
    issuer_arguments,
    refusing_place_store,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from agents.turn import JsonObject
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

ACCOUNTS = "SELECT id, role, kind FROM accounts"
CARDS = "SELECT repository, item, card_hash, asked_by, asked_on, card, account_id, listeners, concerned FROM cards"
PERSON_SUBJECT = "person-subject"

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def test_an_agent_of_the_mcp_group_finds_the_ask_tool_and_has_one_account_of_the_kind_agent_afterwards(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def discover(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        declared = [tools_declared_to(port, mcp_url, token) for _ in range(2)]
        assert declared[0] == declared[1]
        [ask] = [tool for tool in declared[0] if tool.name == "ask"]
        aco_arguments = ask_arguments_schema()
        declared_properties = cast("dict[str, object]", ask.parameters["properties"])
        own = {"place", CARD_HASH_ARGUMENT}
        of_aco = {name: schema for name, schema in declared_properties.items() if name not in own}
        assert own <= set(declared_properties)
        assert of_aco == aco_arguments["properties"]
        assert ask.parameters["properties"][CARD_HASH_ARGUMENT]["type"] == "string"
        assert ask.parameters["properties"]["place"]["const"] == CENTRE.id
        assert set(ask.parameters["required"]) == {"place", *cast("list[str]", aco_arguments["required"])}
        assert ask.parameters["additionalProperties"] == aco_arguments["additionalProperties"]

    serve_on_loopback(build_directory, issuer, discover)

    assert migrated_database.rows(ACCOUNTS) == [(AGENT_SUBJECT, "user", "agent")]


def a_live_person(database: ScratchDatabase, subject: str) -> None:
    """The account `subject` with a session that runs."""
    seed_account(database, subject, sessions=1)


@pytest.mark.parametrize(
    ("admitted", "session_past_its_end"),
    [
        pytest.param(True, False, id="an-admitted-person-with-a-live-session"),
        pytest.param(True, True, id="an-admitted-person-whose-session-is-past-its-end"),
        pytest.param(False, False, id="a-person-with-a-live-session-who-is-not-admitted"),
    ],
)
def test_the_window_lists_the_admitted_people_with_a_live_session_and_the_seated_agents_as_present(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    *,
    admitted: bool,
    session_past_its_end: bool,
) -> None:
    def read(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        if session_past_its_end:
            a_person_past_the_end_of_the_session(migrated_database, LISTENER)
        else:
            a_live_person(migrated_database, LISTENER)
        seat_the_agent(migrated_database, "stay-of-the-test", admitted=(LISTENER,) if admitted else ())
        listener = Party(principal=Principal(iss=ISSUER_URL, sub=LISTENER), kind=PartyKind.PERSON)
        people = (listener,) if admitted and not session_past_its_end else ()
        agent = Party(principal=Principal(iss=ISSUER_URL, sub=AGENT_SUBJECT), kind=PartyKind.AGENT)

        assert window_read_by(port, mcp_url, token, CENTRE) == PlaceWindow(
            generation="stay-of-the-test", starts_at=1, entries=(), present=(*people, agent)
        )
        assert resources_listed_to(port, token) == [STANDING_URI, place_window_uri(CENTRE)]

    serve_on_loopback(build_directory, issuer, read, **everyone_agrees(LISTENER, AGENT_OWNER))


@pytest.mark.parametrize(
    ("seated", "place"),
    [
        pytest.param(False, CENTRE, id="the-centre-without-a-seat"),
        pytest.param(True, PlaceRef(kind=CENTRE.kind, id="elsewhere"), id="another-id-of-the-centres-kind"),
        pytest.param(True, PlaceRef(kind="table", id=CENTRE.id), id="another-kind-of-the-centres-id"),
    ],
)
def test_an_address_the_account_has_no_seat_for_reads_unknown_and_lists_only_its_standing(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    seated: bool,
    place: PlaceRef,
) -> None:
    def read(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        if seated:
            seat_the_agent(migrated_database)

        assert window_read_by(port, mcp_url, token, place) is None
        assert resources_listed_to(port, token) == [STANDING_URI, *([place_window_uri(CENTRE)] if seated else [])]

    serve_on_loopback(build_directory, issuer, read, **everyone_agrees(LISTENER, AGENT_OWNER))


@pytest.mark.parametrize(
    "credential",
    [
        pytest.param(None, id="no-credential"),
        pytest.param("not-a-token", id="a-wrong-token"),
        pytest.param({"scope": "openid"}, id="no-scope"),
        pytest.param({"azp": MCP_CLIENT_ID, "groups": [LOGIN_GROUP]}, id="outside-the-mcp-group"),
        pytest.param({"groups": [AGENT_GROUP]}, id="an-agent-of-no-mcp-group"),
    ],
)
def test_a_refused_caller_leaves_the_store_untouched(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    credential: str | dict[str, object] | None,
) -> None:
    """The credential is no token, or the claims that replace those of an agent's token."""
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT, credential) if isinstance(credential, dict) else credential

    def refuse(port: int) -> None:
        post_to_loopback(port, token)

    serve_on_loopback(build_directory, issuer, refuse)

    assert migrated_database.rows(ACCOUNTS) == []


def test_a_seated_members_ask_is_kept_with_its_card_its_desk_and_day_its_account_and_both_sets(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    answers: list[Relayed[ToolOutcome]] = []

    def ask(port: int) -> None:
        answers.append(card_asked(issuer, mcp_url, port))

    seat_the_agent(migrated_database)
    serve_on_loopback(build_directory, issuer, ask, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert written_of(answer)
    assert answer.parties == AnswerParties(audience=(), present=())
    assert migrated_database.rows(CARDS) == [
        (
            "owner/a",
            7,
            json.loads(answer.answer.content)["card_hash"],
            ASKED_BY,
            date(2026, 12, 1),
            card(),
            AGENT_SUBJECT,
            [LISTENER],
            [CONCERNED],
        )
    ]


@pytest.mark.parametrize(
    ("told_before_a_person_arrived", "kept"),
    [
        pytest.param(False, True, id="told-the-whole-present-is-kept"),
        pytest.param(True, False, id="told-before-a-person-arrived-is-refused-audience-changed-and-keeps-no-card"),
    ],
)
def test_an_ask_is_judged_against_the_windows_present(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    *,
    told_before_a_person_arrived: bool,
    kept: bool,
) -> None:
    answers: list[object] = []

    def ask(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        window = window_read_by(port, mcp_url, token, CENTRE)
        assert window is not None
        present = window.present or ()
        told = (
            tuple(party for party in present if party.kind is PartyKind.AGENT)
            if told_before_a_person_arrived
            else present
        )
        answers.append(tool_called_by(port, mcp_url, token, "ask", ask_arguments(), people_meta(told_present=told)))

    a_live_person(migrated_database, LISTENER)
    seat_the_agent(migrated_database, admitted=(LISTENER,))
    serve_on_loopback(build_directory, issuer, ask, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert (isinstance(answer, Relayed), len(migrated_database.rows(CARDS))) == (kept, int(kept))
    assert kept or answer == RelayedCallRefusal.AUDIENCE_CHANGED


@pytest.mark.parametrize(
    ("servers", "asks_per_server"),
    [pytest.param(1, 2, id="at-once"), pytest.param(2, 1, id="after-a-restart")],
)
def test_the_same_card_again_answers_written_false_and_adds_no_row(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    servers: int,
    asks_per_server: int,
) -> None:
    written: list[bool] = []

    def ask(port: int) -> None:
        for _ in range(asks_per_server):
            written.append(written_of(card_asked(issuer, mcp_url, port)))

    seat_the_agent(migrated_database)
    for _ in range(servers):
        serve_on_loopback(build_directory, issuer, ask, **everyone_agrees(LISTENER, AGENT_OWNER))

    assert written == [True, False]
    assert len(migrated_database.rows(CARDS)) == 1


def refusal_of(arguments: JsonObject) -> CardContractError:
    """The refusal aco's contract raises for the `arguments` of an ask taken without the centre's own two."""
    of_aco = {name: value for name, value in arguments.items() if name not in {"place", CARD_HASH_ARGUMENT}}
    with pytest.raises(CardContractError) as refused:
        AskArguments.from_json(of_aco)
    return refused.value


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param({name: value for name, value in ask_arguments().items() if name != "asked_by"}, id="no-asked-by"),
        pytest.param(ask_arguments(card={**card(), "ruling": "A"}), id="a-card-with-a-ruling"),
        pytest.param(
            ask_arguments(card={**card(), "ruling": "A"}, card_hash="sha256:another"),
            id="a-card-with-a-ruling-and-another-hash",
        ),
    ],
)
def test_an_ask_aco_s_contract_refuses_is_answered_with_its_defects_and_keeps_no_card(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    arguments: JsonObject,
) -> None:
    answers: list[Relayed[ToolOutcome]] = []

    def ask(port: int) -> None:
        answers.append(card_asked(issuer, mcp_url, port, arguments))

    seat_the_agent(migrated_database)
    serve_on_loopback(build_directory, issuer, ask, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert answer.answer.is_error
    assert answer.answer.content == str(refusal_of(arguments))
    assert migrated_database.rows(CARDS) == []


def test_an_ask_with_its_cards_own_hash_is_kept_and_answers_it(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    own_hash = card_hash(card())
    answers: list[Relayed[ToolOutcome]] = []

    def ask(port: int) -> None:
        answers.append(card_asked(issuer, mcp_url, port, ask_arguments(card_hash=own_hash)))

    seat_the_agent(migrated_database)
    serve_on_loopback(build_directory, issuer, ask, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert written_of(answer)
    assert json.loads(answer.answer.content)["card_hash"] == own_hash
    assert [kept for (_, _, kept, *_) in migrated_database.rows(CARDS)] == [own_hash]


@pytest.mark.parametrize(
    "sent_hash",
    [
        pytest.param("sha256:another", id="another-hash"),
        pytest.param(None, id="null"),
        pytest.param(7, id="no-string"),
    ],
)
@pytest.mark.parametrize(
    "kept_before",
    [pytest.param(False, id="into-an-empty-store"), pytest.param(True, id="against-the-card-already-kept")],
)
def test_an_ask_whose_card_hash_is_not_its_cards_is_refused_and_leaves_the_cards_as_they_were(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    *,
    kept_before: bool,
    sent_hash: str | int | None,
) -> None:
    cards_before: list[object] = []
    answers: list[Relayed[ToolOutcome]] = []

    def ask(port: int) -> None:
        if kept_before:
            assert written_of(card_asked(issuer, mcp_url, port))
        cards_before.extend(migrated_database.rows(CARDS))
        answers.append(card_asked(issuer, mcp_url, port, ask_arguments(card_hash=sent_hash)))

    seat_the_agent(migrated_database)
    serve_on_loopback(build_directory, issuer, ask, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert answer.answer == ToolOutcome(CARD_HASH_DIFFERS, is_error=True)
    assert len(cards_before) == int(kept_before)
    assert migrated_database.rows(CARDS) == cards_before


@pytest.mark.parametrize(
    ("seated", "token_claims", "meta", "refusal"),
    [
        pytest.param(False, None, people_meta(), RelayedCallRefusal.NOT_HELD, id="an-account-without-a-seat"),
        pytest.param(True, None, people_meta(concerned=None), RelayedCallRefusal.PEOPLE_MISSING, id="no-concerned"),
        pytest.param(True, None, people_meta(listeners=None), RelayedCallRefusal.PEOPLE_MISSING, id="no-listeners"),
        pytest.param(
            True,
            None,
            people_meta(issuer="https://another.example/realms/other"),
            RelayedCallRefusal.ANOTHER_ISSUER,
            id="a-set-of-another-issuer",
        ),
        pytest.param(
            True,
            {"sub": PERSON_SUBJECT, "azp": MCP_CLIENT_ID, "groups": [LOGIN_GROUP, MCP_GROUP]},
            people_meta(),
            RelayedCallRefusal.NOT_AN_AGENT_ACCOUNT,
            id="a-persons-token",
        ),
        pytest.param(True, None, None, ToolOutcome(no_call_meta_text("ask"), is_error=True), id="no-call-meta"),
    ],
)
def test_a_refused_ask_keeps_no_card(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    seated: bool,
    token_claims: dict[str, object] | None,
    meta: CallMeta | None,
    refusal: RelayedCallRefusal | ToolOutcome,
) -> None:
    answers: list[object] = []
    if seated:
        seat_the_agent(migrated_database)
    if token_claims is not None:
        seed_account(migrated_database, PERSON_SUBJECT)

    def ask(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT, token_claims)
        answers.append(tool_called_by(port, mcp_url, token, "ask", ask_arguments(), meta))

    serve_on_loopback(build_directory, issuer, ask)

    assert answers == [refusal]
    assert migrated_database.rows(CARDS) == []


def a_persons_resource_list(port: int, _url: str, token: str) -> list[str]:
    return resources_listed_to(port, token)


def a_persons_window_read(port: int, url: str, token: str) -> PlaceWindow | None:
    return window_read_by(port, url, token, CENTRE)


@pytest.mark.parametrize(
    ("read", "answer"),
    [
        pytest.param(a_persons_resource_list, [], id="her-resource-list"),
        pytest.param(a_persons_window_read, None, id="her-window-read"),
    ],
)
def test_a_persons_read_at_mcp_while_a_stay_should_end_writes_no_book_row_under_her_account(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    read: Callable[[int, str, str], object],
    answer: object,
) -> None:
    answers: list[object] = []
    persons_claims = {"sub": PERSON_SUBJECT, "azp": MCP_CLIENT_ID, "groups": [LOGIN_GROUP, MCP_GROUP]}

    def read_as_a_person(port: int) -> None:
        answers.append(read(port, mcp_url, resource_token(issuer, mcp_url, AGENT_SUBJECT, persons_claims)))

    seat_the_agent(migrated_database)
    seed_account(migrated_database, PERSON_SUBJECT)
    serve_on_loopback(build_directory, issuer, read_as_a_person)

    assert answers == [answer]
    assert migrated_database.rows("SELECT account_id FROM centre_seats") == []
    assert migrated_database.rows("SELECT agent_account_id FROM centre_book") == [(AGENT_SUBJECT,)]


def test_the_asking_account_without_a_seat_exists_from_its_admission(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def ask(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        tool_called_by(port, mcp_url, token, "ask", ask_arguments(), people_meta())

    serve_on_loopback(build_directory, issuer, ask)

    assert [account for (account, _, _) in migrated_database.rows(ACCOUNTS)] == [AGENT_SUBJECT]


def test_no_log_line_carries_a_cards_text_at_the_default_level(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def ask(port: int) -> None:
        assert written_of(card_asked(issuer, mcp_url, port))

    seat_the_agent(migrated_database)
    serve_on_loopback(build_directory, issuer, ask, **everyone_agrees(LISTENER, AGENT_OWNER))

    lines = capsys.readouterr()
    assert lines.out
    assert CARD_TEXT not in lines.out + lines.err


def test_a_redis_that_refuses_the_subscription_ends_the_served_start_in_one_line_naming_the_setting(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    capsys: pytest.CaptureFixture[str],
) -> None:
    arguments = ["serve", "--host", "127.0.0.1", "--port", "0"]
    issuer_settings = issuer_arguments(issuer)

    with pytest.raises(SystemExit) as refusal:
        main(
            arguments,
            run_server=serve,
            build_directory=build_directory,
            place_store=refusing_place_store,
            **issuer_settings,
        )

    assert refusal.value.code == 1
    [line] = [line for line in capsys.readouterr().err.splitlines() if REDIS_URL_SETTING in line]
    assert line.startswith(f"{REDIS_URL_SETTING} names a Redis that refuses")
