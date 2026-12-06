"""Board's `/mcp` composed by `board serve` over a migrated database: an admitted agent has an account of the kind
agent afterwards, a seated account reads the centre's window and asks it a card, which the centre keeps once, and a
refused caller or ask leaves the store as it was."""

import json
from datetime import date
from typing import TYPE_CHECKING, cast

import pytest
from aco.card_contract import AskArguments, CardContractError, ask_arguments_schema
from agents.mcp_client.results import Relayed
from agents.member import AnswerParties, CallMeta, PlaceRef, PlaceWindow, RelayedCallRefusal, place_window_uri
from agents.tools import ToolOutcome
from agents.turn import Principal

from board.config.settings import REDIS_URL_SETTING
from board.host.main import main, serve
from board.web.ask import NO_CALL_META_TEXT
from board.web.centre import CENTRE
from tests.support.card import ASKED_BY, CARD_TEXT, ask_arguments, card
from tests.support.mcp import (
    AGENT_SUBJECT,
    SEAT_GENERATION,
    post_to_loopback,
    resource_token,
    resources_listed_to,
    seat_the_agent,
    tool_called_by,
    tools_declared_to,
    window_read_by,
)
from tests.support.people import seed_account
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
    from pathlib import Path

    from agents.turn import JsonObject
    from webauth_testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

ACCOUNTS = "SELECT id, role, kind FROM accounts"
CARDS = "SELECT repository, item, card_hash, asked_by, asked_on, card, account_id, listeners, concerned FROM cards"
PERSON_SUBJECT = "person-subject"
LISTENER = "listener-anna"
CONCERNED = "concerned-berta"

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def test_an_agent_of_the_mcp_group_finds_the_ask_tool_and_has_one_account_of_the_kind_agent_afterwards(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def discover(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        declared = [tools_declared_to(port, mcp_url, token) for _ in range(2)]
        assert [[tool.name for tool in tools] for tools in declared] == [["ask"], ["ask"]]
        [ask] = declared[0]
        aco_arguments = ask_arguments_schema()
        declared_properties = cast("dict[str, object]", ask.parameters["properties"])
        without_place = {name: schema for name, schema in declared_properties.items() if name != "place"}
        assert "place" in declared_properties
        assert without_place == aco_arguments["properties"]
        assert ask.parameters["properties"]["place"]["const"] == CENTRE.id
        assert set(ask.parameters["required"]) == {"place", *cast("list[str]", aco_arguments["required"])}
        assert ask.parameters["additionalProperties"] == aco_arguments["additionalProperties"]

    serve_on_loopback(build_directory, issuer, discover)

    assert migrated_database.rows(ACCOUNTS) == [(AGENT_SUBJECT, "user", "agent")]


def test_a_seat_row_makes_its_agent_account_read_the_centres_window_and_list_its_address(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        seat_the_agent(migrated_database)

        assert window_read_by(port, mcp_url, token, CENTRE) == PlaceWindow(
            generation=SEAT_GENERATION, starts_at=1, entries=()
        )
        assert resources_listed_to(port, token) == [place_window_uri(CENTRE)]

    serve_on_loopback(build_directory, issuer, read)


@pytest.mark.parametrize(
    ("seated", "place"),
    [
        pytest.param(False, CENTRE, id="the-centre-without-a-seat"),
        pytest.param(True, PlaceRef(kind=CENTRE.kind, id="elsewhere"), id="another-id-of-the-centres-kind"),
        pytest.param(True, PlaceRef(kind="table", id=CENTRE.id), id="another-kind-of-the-centres-id"),
    ],
)
def test_an_address_the_account_has_no_seat_for_reads_unknown_and_lists_none(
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
        assert resources_listed_to(port, token) == ([place_window_uri(CENTRE)] if seated else [])

    serve_on_loopback(build_directory, issuer, read)


@pytest.mark.parametrize(
    ("credential", "status"),
    [
        pytest.param(None, 401, id="no-credential"),
        pytest.param("not-a-token", 401, id="a-wrong-token"),
        pytest.param({"scope": "openid"}, 403, id="no-scope"),
        pytest.param({"azp": MCP_CLIENT_ID, "groups": [LOGIN_GROUP]}, 403, id="outside-the-mcp-group"),
        pytest.param({"groups": [AGENT_GROUP]}, 403, id="an-agent-of-no-mcp-group"),
    ],
)
def test_a_refused_caller_leaves_the_store_untouched(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    credential: str | dict[str, object] | None,
    status: int,
) -> None:
    """The credential is no token, or the claims that replace those of an agent's token."""
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT, credential) if isinstance(credential, dict) else credential
    statuses: list[int] = []

    def refuse(port: int) -> None:
        statuses.append(post_to_loopback(port, token).status_code)

    serve_on_loopback(build_directory, issuer, refuse)

    assert statuses == [status]
    assert migrated_database.rows(ACCOUNTS) == []


def people_meta(
    *,
    listeners: tuple[str, ...] | None = (LISTENER,),
    concerned: tuple[str, ...] | None = (CONCERNED,),
    issuer: str = ISSUER_URL,
) -> CallMeta:
    """The meta of a call whose turn reached `listeners` and drew on `concerned`, named under `issuer`."""

    def principals(subjects: tuple[str, ...] | None) -> tuple[Principal, ...] | None:
        return None if subjects is None else tuple(Principal(iss=issuer, sub=subject) for subject in subjects)

    return CallMeta(told_present=(), listeners=principals(listeners), concerned=principals(concerned))


def card_asked(
    issuer: FakeIssuer, mcp_url: str, port: int, arguments: JsonObject | None = None, meta: CallMeta | None = None
) -> Relayed[ToolOutcome]:
    """The answer to the agent's ask of `arguments` with the people of `meta`, which the front relayed."""
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
    answer = tool_called_by(port, mcp_url, token, "ask", arguments or ask_arguments(), meta or people_meta())
    assert isinstance(answer, Relayed)
    return answer


def written_of(answer: Relayed[ToolOutcome]) -> bool:
    assert not answer.answer.is_error
    return json.loads(answer.answer.content)["written"]


def test_a_seated_members_ask_is_kept_with_its_card_its_desk_and_day_its_account_and_both_sets(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    answers: list[Relayed[ToolOutcome]] = []

    def ask(port: int) -> None:
        answers.append(card_asked(issuer, mcp_url, port))

    seat_the_agent(migrated_database)
    serve_on_loopback(build_directory, issuer, ask)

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
        serve_on_loopback(build_directory, issuer, ask)

    assert written == [True, False]
    assert len(migrated_database.rows(CARDS)) == 1


def refusal_of(arguments: JsonObject) -> CardContractError:
    """The refusal aco's contract raises for the `arguments` of an ask taken without their place."""
    placeless = {name: value for name, value in arguments.items() if name != "place"}
    with pytest.raises(CardContractError) as refused:
        AskArguments.from_json(placeless)
    return refused.value


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param({name: value for name, value in ask_arguments().items() if name != "asked_by"}, id="no-asked-by"),
        pytest.param(ask_arguments(card={**card(), "ruling": "A"}), id="a-card-with-a-ruling"),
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
    serve_on_loopback(build_directory, issuer, ask)

    [answer] = answers
    assert answer.answer.is_error
    assert answer.answer.content == str(refusal_of(arguments))
    assert migrated_database.rows(CARDS) == []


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
        pytest.param(True, None, None, ToolOutcome(NO_CALL_META_TEXT, is_error=True), id="no-call-meta"),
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
    serve_on_loopback(build_directory, issuer, ask)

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
