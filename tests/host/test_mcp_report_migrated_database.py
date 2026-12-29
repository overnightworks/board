"""An agent's report of what still waits, at Board's `/mcp` composed by `board serve` over a migrated database, and what
meets such a report: the people erase of the agent's owner and the send-away of the agent."""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, cast

import httpx2
import pytest
from aco.card_contract import MAXIMUM_ITEM, MINIMUM_ITEM
from agents.mcp_client.results import Relayed
from agents.member import RelayedCallRefusal
from agents.tools import ToolOutcome
from psycopg.types.json import Jsonb
from webauth.ports import AccountKind

from board.tool_contract import MOST_ENTRIES, STEPS_ARGUMENT, WaitingStep
from board.web.ask import no_call_meta_text
from tests.support.calling import (
    AGENT_NAME,
    OWNER,
    VIEWER,
    ServedCentre,
    everyone_agrees,
    serve_the_centre,
    the_seats_hold,
)
from tests.support.card import (
    CARD_ITEM,
    CARD_REPOSITORY,
    STEP_EXPECTED,
    STEP_LINE,
    STEP_PASTE,
    STEP_PURPOSE,
    ask_arguments,
    report_arguments,
    waiting_step,
)
from tests.support.loopback import ToLoopbackSync
from tests.support.mcp import (
    AGENT_OWNER,
    AGENT_SUBJECT,
    CONCERNED,
    LISTENER,
    meta_of_the_present,
    people_meta,
    resource_token,
    seat_the_agent,
    tool_called_by,
    tool_relayed,
    tools_declared_to,
)
from tests.support.people import (
    card_hash,
    counted,
    erase,
    people_token,
    reports_held,
    seat_account,
    seed_account,
    seed_card,
    seed_report,
    steps_held,
)
from tests.support.serve import serve_on_loopback
from tests.support.sign_in import LOGIN_GROUP, MCP_CLIENT_ID, MCP_GROUP, PUBLIC_ORIGIN
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future
    from pathlib import Path

    from agents.member import CallMeta
    from agents.turn import JsonObject
    from httpx2 import Response
    from pydantic import JsonValue
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("logging_restored", "sign_in_settings", "people_client"),
]

ANOTHER_AGENT = "another-agent"
PERSON_SUBJECT = "person-subject"
ANOTHER_REPOSITORY = "owner/s"
BOTH_REPOSITORIES = [CARD_REPOSITORY, ANOTHER_REPOSITORY]
ANOTHER_LISTENER = "listener-clara"
CARDS_HELD = "SELECT repository, item, account_id FROM cards ORDER BY repository, item"
# The cards by the number a case names them with: the agent's two in one repository, another account's there, and the
# agent's in another repository, whose item has the number of its first.
THE_FOUR_CARDS = {
    1: (CARD_REPOSITORY, 1, AGENT_SUBJECT),
    2: (CARD_REPOSITORY, 2, AGENT_SUBJECT),
    3: (CARD_REPOSITORY, 3, ANOTHER_AGENT),
    4: (ANOTHER_REPOSITORY, 1, AGENT_SUBJECT),
}
LEFT_OUT = object()  # The change that drops an argument from a report.

# What a keeping write holds of the agent's seat until it commits.
HOLD_THE_SEAT_AS_A_KEEPING_WRITE = "SELECT account_id FROM centre_seats FOR KEY SHARE"


def seed_numbered_card(
    database: ScratchDatabase,
    number: int,
    *,
    listeners: tuple[str, ...] = (LISTENER,),
    concerned: tuple[str, ...] = (CONCERNED,),
) -> None:
    """The card of `number`, naming `listeners` and `concerned`."""
    repository, item, account_id = THE_FOUR_CARDS[number]
    seed_card(database, account_id, item=item, repository=repository, listeners=listeners, concerned=concerned)


def seed_the_four_cards(
    database: ScratchDatabase,
    *,
    fourth_listeners: tuple[str, ...] = (LISTENER,),
    fourth_concerned: tuple[str, ...] = (CONCERNED,),
) -> None:
    """The agent, seated, with its cards 1, 2 and 4, and another account with its card 3. Each card names the people
    the calls send, the fourth `fourth_listeners` and `fourth_concerned`. The fourth is kept first, so the order the
    cards were kept in is not the order of their repositories' names."""
    seat_the_agent(database)
    seed_account(database, ANOTHER_AGENT, kind=AccountKind.AGENT)
    seed_numbered_card(database, 4, listeners=fourth_listeners, concerned=fourth_concerned)
    for number in (1, 2, 3):
        seed_numbered_card(database, number)


def waiting_for(*numbers: int) -> list[JsonObject]:
    """What a report says of the cards of `numbers` that still wait."""
    return [
        {"repository": repository, "item": item, "card_hash": card_hash(item)}
        for repository, item, _ in (THE_FOUR_CARDS[number] for number in numbers)
    ]


def a_report_sent(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    arguments: JsonObject,
    listeners: tuple[str, ...],
) -> int:
    """How many cards the seated agent's report of `arguments`, from a call with `listeners`, answers it removed."""
    removed: list[int] = []

    def send(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        meta = meta_of_the_present(port, mcp_url, token, listeners)
        answer = tool_relayed(issuer, mcp_url, port, "report_waiting", arguments, meta)
        assert not answer.answer.is_error, answer.answer.content
        removed.append(json.loads(answer.answer.content)["removed"])

    serve_on_loopback(build_directory, issuer, send, **everyone_agrees(LISTENER, AGENT_OWNER))
    [count] = removed
    return count


@pytest.mark.parametrize(
    ("read", "waiting", "incomplete", "left", "added"),
    [
        pytest.param(
            BOTH_REPOSITORIES,
            waiting_for(1, 2, 4),
            [],
            [1, 2, 3, 4],
            [],
            id="naming-every-card-of-its-own-removes-none",
        ),
        pytest.param(
            BOTH_REPOSITORIES, waiting_for(1, 4), [], [1, 3, 4], [], id="removes-the-one-card-it-does-not-name"
        ),
        pytest.param(
            BOTH_REPOSITORIES,
            [{**waiting_for(1)[0], "card_hash": "sha256:changed"}, *waiting_for(2, 4)],
            [],
            [2, 3, 4],
            [],
            id="removes-a-card-it-names-under-another-hash",
        ),
        pytest.param(
            BOTH_REPOSITORIES,
            [],
            [],
            [3],
            [],
            id="naming-nothing-removes-every-card-of-its-own-and-no-other-accounts",
        ),
        pytest.param(
            BOTH_REPOSITORIES,
            [],
            [{"repository": ANOTHER_REPOSITORY}],
            [3, 4],
            [],
            id="keeps-every-card-of-a-repository-it-read-and-could-not-cover-and-names-it-once",
        ),
        pytest.param(
            BOTH_REPOSITORIES,
            [],
            [{"repository": CARD_REPOSITORY, "item": 1}],
            [1, 3],
            [],
            id="keeps-the-card-of-an-item-it-could-not-cover",
        ),
        pytest.param(
            BOTH_REPOSITORIES,
            waiting_for(1, 2, 4),
            [{"repository": CARD_REPOSITORY, "item": 9}],
            [1, 2, 3, 4],
            [],
            id="keeps-a-gap-of-an-item-without-a-card",
        ),
        pytest.param(
            BOTH_REPOSITORIES,
            [*waiting_for(1, 2, 4), {"repository": CARD_REPOSITORY, "item": 8, "card_hash": card_hash(8)}],
            [],
            [1, 2, 3, 4],
            [],
            id="adds-no-card-it-names-that-board-does-not-hold",
        ),
        pytest.param(
            [CARD_REPOSITORY],
            waiting_for(1, 2),
            [],
            [1, 2, 3, 4],
            [{"repository": ANOTHER_REPOSITORY}],
            id="keeps-and-names-the-card-of-a-repository-it-did-not-read",
        ),
        pytest.param(
            BOTH_REPOSITORIES,
            waiting_for(1, 2),
            [],
            [1, 2, 3],
            [],
            id="removes-the-card-of-a-second-repository-it-read",
        ),
        pytest.param(
            [],
            [],
            [],
            [1, 2, 3, 4],
            [{"repository": CARD_REPOSITORY}, {"repository": ANOTHER_REPOSITORY}],
            id="having-read-nothing-removes-nothing-and-names-each-repository-once-by-name",
        ),
        pytest.param(
            [CARD_REPOSITORY],
            waiting_for(1, 2),
            [{"repository": ANOTHER_REPOSITORY}],
            [1, 2, 3, 4],
            [],
            id="adds-no-repository-it-already-names-whole",
        ),
        pytest.param(
            [CARD_REPOSITORY],
            waiting_for(1, 2),
            [{"repository": ANOTHER_REPOSITORY, "item": 1}],
            [1, 2, 3, 4],
            [{"repository": ANOTHER_REPOSITORY}],
            id="adds-a-repository-it-names-only-an-item-of-after-the-sent-entry",
        ),
        pytest.param(
            [*BOTH_REPOSITORIES, "owner/t"],
            waiting_for(1, 2, 4),
            [],
            [1, 2, 3, 4],
            [],
            id="adds-no-repository-it-read-that-board-holds-no-card-of",
        ),
    ],
)
def test_a_report_removes_the_cards_of_its_account_that_it_does_not_name_and_keeps_one_report(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    read: list[str],
    waiting: list[JsonObject],
    incomplete: list[JsonObject],
    left: list[int],
    added: list[JsonObject],
) -> None:
    seed_the_four_cards(migrated_database)
    before = datetime.now(UTC)

    arguments = report_arguments(waiting, incomplete, read)

    removed = a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER,))

    assert removed == len(THE_FOUR_CARDS) - len(left)
    assert sorted(migrated_database.rows(CARDS_HELD)) == sorted(THE_FOUR_CARDS[number] for number in left)
    [(account_id, reported_at, *kept)] = reports_held(migrated_database)
    assert (account_id, kept) == (AGENT_SUBJECT, [[*incomplete, *added], [LISTENER], [CONCERNED]])
    assert before <= reported_at <= datetime.now(UTC)


def test_a_report_neither_removes_nor_names_a_repository_that_only_another_account_holds_a_card_of(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seat_the_agent(migrated_database)
    seed_account(migrated_database, ANOTHER_AGENT, kind=AccountKind.AGENT)
    seed_numbered_card(migrated_database, 3)
    seed_numbered_card(migrated_database, 4)
    arguments = report_arguments(waiting_for(4), read=[ANOTHER_REPOSITORY])

    removed = a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER,))

    assert removed == 0
    assert sorted(migrated_database.rows(CARDS_HELD)) == sorted([THE_FOUR_CARDS[3], THE_FOUR_CARDS[4]])
    [(_, _, incomplete, *_)] = reports_held(migrated_database)
    assert incomplete == []


# What a held card or step names, against a report whose listeners are the listener and another one and whose
# concerned is the concerned person, and what that report then adds for its repository.
HELD_PEOPLE_AGAINST_THE_REPORTS = [
    pytest.param((LISTENER,), (CONCERNED,), [], id="a-listener-of-the-report-it-does-not-name"),
    pytest.param((LISTENER,), (ANOTHER_LISTENER, CONCERNED), [], id="a-listener-of-the-report-it-only-concerns"),
    pytest.param((LISTENER, ANOTHER_LISTENER), (), [], id="a-concerned-person-of-the-report-it-does-not-name"),
    pytest.param(
        (LISTENER, ANOTHER_LISTENER, CONCERNED),
        (),
        [{"repository": ANOTHER_REPOSITORY}],
        id="a-concerned-person-of-the-report-it-lists-as-a-listener",
    ),
]


@pytest.mark.parametrize(("card_listeners", "card_concerned", "added"), HELD_PEOPLE_AGAINST_THE_REPORTS)
def test_a_report_names_a_repository_it_did_not_read_only_where_the_held_card_names_all_its_people(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    card_listeners: tuple[str, ...],
    card_concerned: tuple[str, ...],
    added: list[JsonObject],
) -> None:
    seed_the_four_cards(migrated_database, fourth_listeners=card_listeners, fourth_concerned=card_concerned)
    arguments = report_arguments(waiting_for(1, 2), read=[CARD_REPOSITORY])

    removed = a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER, ANOTHER_LISTENER))

    assert removed == 0
    assert sorted(migrated_database.rows(CARDS_HELD)) == sorted(THE_FOUR_CARDS.values())
    [(_, _, incomplete, *_)] = reports_held(migrated_database)
    assert incomplete == added


def test_a_report_of_the_most_entries_in_every_list_is_kept_and_removes_the_card_it_leaves_out(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seed_the_four_cards(migrated_database)
    others = range(MOST_ENTRIES - len(BOTH_REPOSITORIES))
    read = [*BOTH_REPOSITORIES, *(f"owner/read-{number}" for number in others)]
    waiting: list[JsonObject] = [
        *waiting_for(1, 4),
        *({"repository": CARD_REPOSITORY, "item": 100 + number, "card_hash": card_hash(number)} for number in others),
    ]
    # Whole repositories and single items in turn, which the removal binds in different ways.
    incomplete: list[JsonObject] = [
        {"repository": f"owner/gap-{number}", **({"item": number} if number % 2 else {})}
        for number in range(MOST_ENTRIES)
    ]
    assert [len(entries) for entries in (read, waiting, incomplete)] == [MOST_ENTRIES] * 3

    removed = a_report_sent(build_directory, issuer, mcp_url, report_arguments(waiting, incomplete, read), (LISTENER,))

    assert removed == 1
    assert sorted(migrated_database.rows(CARDS_HELD)) == sorted(THE_FOUR_CARDS[number] for number in (1, 3, 4))
    [(_, _, kept, *_)] = reports_held(migrated_database)
    assert kept == incomplete


def declared_report_parameters(build_directory: Path, issuer: FakeIssuer, mcp_url: str) -> JsonObject:
    """The input schema of `report_waiting` as the endpoint declares it to the agent."""
    declared: list[JsonObject] = []

    def discover(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        [report] = [tool for tool in tools_declared_to(port, mcp_url, token) if tool.name == "report_waiting"]
        declared.append(report.parameters)

    serve_on_loopback(build_directory, issuer, discover)

    [parameters] = declared
    return parameters


def test_the_endpoint_declares_the_place_and_three_bounded_lists_as_required_and_offers_no_null(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    parameters = declared_report_parameters(build_directory, issuer, mcp_url)

    lists = ("waiting", "incomplete", "read")
    properties = cast("dict[str, JsonObject]", parameters["properties"])
    assert set(cast("list[str]", parameters["required"])) == {"place", *lists}
    assert [properties[name]["maxItems"] for name in lists] == [MOST_ENTRIES] * len(lists)
    for name, item_is_required in (("waiting", True), ("incomplete", False)):
        entry = cast("JsonObject", properties[name]["items"])
        item = cast("dict[str, JsonObject]", entry["properties"])["item"]
        assert (item["type"], item["minimum"], item["maximum"]) == ("integer", MINIMUM_ITEM, MAXIMUM_ITEM)
        assert ("item" in cast("list[str]", entry["required"])) is item_is_required
    assert "null" not in json.dumps(parameters)


def test_the_endpoint_declares_steps_as_an_optional_bounded_list_of_the_records_keys(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    parameters = declared_report_parameters(build_directory, issuer, mcp_url)

    steps = cast("dict[str, JsonObject]", parameters["properties"])[STEPS_ARGUMENT]
    entry = cast("JsonObject", steps["items"])
    properties = cast("dict[str, JsonObject]", entry["properties"])
    assert STEPS_ARGUMENT not in cast("list[str]", parameters["required"])
    assert (steps["type"], steps["maxItems"]) == ("array", MOST_ENTRIES)
    assert set(properties) == set(WaitingStep.model_fields)
    assert set(cast("list[str]", entry["required"])) == set(WaitingStep.model_fields)
    assert entry["additionalProperties"] is False
    assert (properties["item"]["minimum"], properties["item"]["maximum"]) == (MINIMUM_ITEM, MAXIMUM_ITEM)


# The report before the one under test, long enough ago that its time differs.
EARLIER = timedelta(minutes=2)
HELD_STEP = waiting_step(repository=ANOTHER_REPOSITORY, item=1)


def seed_a_held_step(
    database: ScratchDatabase,
    step: JsonObject = HELD_STEP,
    *,
    listeners: tuple[str, ...] = (LISTENER,),
    concerned: tuple[str, ...] = (CONCERNED,),
    steps_came_with_the_report: bool = True,
) -> None:
    """The seated agent's earlier report, which holds `step` and names `listeners` and `concerned`."""
    seat_the_agent(database)
    reported_at = datetime.now(UTC) - EARLIER
    seed_report(
        database,
        AGENT_SUBJECT,
        listeners=listeners,
        concerned=concerned,
        reported_at=reported_at,
        steps=[step],
        steps_reported_at=None if steps_came_with_the_report else reported_at - EARLIER,
    )


def kept_steps_and_gaps(database: ScratchDatabase) -> tuple[object, object]:
    """The steps and the gaps of the one report held, whose steps came with it."""
    [(_, reported_at, incomplete, *_)] = reports_held(database)
    [(_, steps, steps_reported_at)] = steps_held(database)
    assert steps_reported_at == reported_at
    return steps, incomplete


def test_a_report_with_steps_keeps_them_under_its_time_and_logs_no_text_of_theirs(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seat_the_agent(migrated_database)
    steps: list[JsonValue] = [waiting_step(), waiting_step(item=CARD_ITEM + 1, since="2026-11-30")]
    before = datetime.now(UTC)
    capsys.readouterr()

    arguments = report_arguments(read=[CARD_REPOSITORY], steps=steps)
    a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER,))

    assert kept_steps_and_gaps(migrated_database) == (steps, [])
    [(_, reported_at, *_)] = reports_held(migrated_database)
    assert before <= reported_at
    output = capsys.readouterr().out
    assert not any(text in output for text in (STEP_LINE, STEP_PURPOSE, STEP_EXPECTED, "schluessel"))


@pytest.mark.parametrize(
    "steps",
    [
        pytest.param([waiting_step(repository=ANOTHER_REPOSITORY, item=2)], id="replaces-them"),
        pytest.param([], id="an-empty-list-empties-them"),
    ],
)
def test_a_later_report_that_read_the_repository_replaces_its_steps(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    steps: list[JsonValue],
) -> None:
    seed_a_held_step(migrated_database)

    arguments = report_arguments(read=[ANOTHER_REPOSITORY], steps=steps)
    a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER,))

    assert kept_steps_and_gaps(migrated_database) == (steps, [])


def test_a_report_that_neither_read_nor_named_a_held_steps_repository_keeps_the_step_and_names_it_each_time(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seed_a_held_step(migrated_database)
    sent = waiting_step()
    arguments = report_arguments(read=[CARD_REPOSITORY], steps=[sent])

    for _ in ("first", "second"):
        a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER,))

        assert kept_steps_and_gaps(migrated_database) == ([sent, HELD_STEP], [{"repository": ANOTHER_REPOSITORY}])


@pytest.mark.parametrize(
    ("incomplete", "with_a_card", "named"),
    [
        pytest.param(
            [{"repository": ANOTHER_REPOSITORY}],
            False,
            [{"repository": ANOTHER_REPOSITORY}],
            id="named-whole-by-the-report",
        ),
        pytest.param([], True, [{"repository": ANOTHER_REPOSITORY}], id="of-which-board-holds-a-card-too"),
        pytest.param(
            [{"repository": ANOTHER_REPOSITORY, "item": 9}],
            False,
            [{"repository": ANOTHER_REPOSITORY, "item": 9}, {"repository": ANOTHER_REPOSITORY}],
            id="of-which-the-report-names-only-an-item",
        ),
    ],
)
def test_a_report_keeps_the_step_of_an_unread_repository_and_names_it_whole_once(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    incomplete: list[JsonObject],
    with_a_card: bool,
    named: list[JsonObject],
) -> None:
    seed_a_held_step(migrated_database)
    if with_a_card:
        seed_numbered_card(migrated_database, 4)

    arguments = report_arguments(incomplete=incomplete, read=[CARD_REPOSITORY], steps=[])
    a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER,))

    assert kept_steps_and_gaps(migrated_database) == ([HELD_STEP], named)


def test_a_report_drops_the_earlier_step_of_an_item_it_read_and_could_not_cover(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seed_a_held_step(migrated_database)
    gap: JsonObject = {"repository": ANOTHER_REPOSITORY, "item": 1}

    arguments = report_arguments(incomplete=[gap], read=[ANOTHER_REPOSITORY], steps=[])
    a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER,))

    assert kept_steps_and_gaps(migrated_database) == ([], [gap])


@pytest.mark.parametrize(("held_listeners", "held_concerned", "added"), HELD_PEOPLE_AGAINST_THE_REPORTS)
def test_a_report_keeps_an_earlier_step_only_for_people_who_all_had_it(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    held_listeners: tuple[str, ...],
    held_concerned: tuple[str, ...],
    added: list[JsonObject],
) -> None:
    seed_a_held_step(migrated_database, listeners=held_listeners, concerned=held_concerned)

    arguments = report_arguments(read=[CARD_REPOSITORY], steps=[])
    a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER, ANOTHER_LISTENER))

    assert kept_steps_and_gaps(migrated_database) == ([HELD_STEP] if added else [], added)


def test_a_report_keeps_no_step_of_a_report_they_did_not_come_with(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seed_a_held_step(migrated_database, steps_came_with_the_report=False)

    arguments = report_arguments(read=[CARD_REPOSITORY], steps=[])
    a_report_sent(build_directory, issuer, mcp_url, arguments, (LISTENER,))

    assert kept_steps_and_gaps(migrated_database) == ([], [])


def test_a_report_without_steps_empties_the_steps_and_their_time(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seed_a_held_step(migrated_database)

    a_report_sent(build_directory, issuer, mcp_url, report_arguments(read=[CARD_REPOSITORY]), (LISTENER,))

    assert steps_held(migrated_database) == [(AGENT_SUBJECT, None, None)]


def test_a_report_that_meets_another_of_its_account_keeps_the_step_that_one_brings(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seed_a_held_step(migrated_database)
    brought = waiting_step(repository=ANOTHER_REPOSITORY, item=2)
    arguments = report_arguments(read=[CARD_REPOSITORY], steps=[])
    answers: list[Relayed[ToolOutcome]] = []

    def report_while_another_is_kept(port: int) -> None:
        with ThreadPoolExecutor(max_workers=1) as pool:
            with migrated_database.connect() as other, other.transaction():
                other.execute(
                    "UPDATE card_reports SET steps = %s, reported_at = now(), steps_reported_at = now()",
                    [Jsonb([brought])],
                )
                call = pool.submit(tool_relayed, issuer, mcp_url, port, "report_waiting", arguments)
                wait_for(lambda: migrated_database.waiting_for_a_lock() == 1)
            answers.append(call.result(WAIT_SECONDS))

    serve_on_loopback(build_directory, issuer, report_while_another_is_kept, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert not answer.answer.is_error, answer.answer.content
    assert kept_steps_and_gaps(migrated_database) == ([brought], [{"repository": ANOTHER_REPOSITORY}])


def longer_than_it_may_be(field: str) -> str:
    """A text one character over the bound the record declares for `field`."""
    bound = cast("dict[str, dict[str, int]]", WaitingStep.model_json_schema()["properties"])[field]["maxLength"]
    return "x" * (bound + 1)


@pytest.mark.parametrize(
    ("steps", "named"),
    [
        pytest.param([waiting_step(step=" \n\t")], "steps.0.step", id="a-blank-text"),
        pytest.param([waiting_step(paste="make \x1b[31m")], "steps.0.paste", id="an-escape"),
        pytest.param([waiting_step(paste="make \u202eneu")], "steps.0.paste", id="a-bidi-override"),
        pytest.param([waiting_step(step="ma\u200bke")], "steps.0.step", id="a-zero-width-space"),
        pytest.param([waiting_step(expected="neu\x00")], "steps.0.expected", id="a-nul"),
        pytest.param([waiting_step(purpose="eins\r\nzwei")], "steps.0.purpose", id="a-carriage-return"),
        pytest.param([waiting_step(asked_by="eins\u2028zwei")], "steps.0.asked_by", id="a-line-separator"),
        *(
            pytest.param(
                [waiting_step(**{field: longer_than_it_may_be(field)})], f"steps.0.{field}", id=f"a-{field}-too-long"
            )
            for field in ("repository", "step", "asked_by", "purpose", "paste", "expected")
        ),
        pytest.param([waiting_step(item=0)], "steps.0.item", id="an-item-below-one"),
        pytest.param([waiting_step(item=MAXIMUM_ITEM + 1)], "steps.0.item", id="an-item-above-the-most"),
        pytest.param([waiting_step(since="gestern")], "steps.0.since", id="no-date"),
        pytest.param([waiting_step(url="https://example.test/1")], "steps.0.[key]", id="a-key-the-record-lacks"),
        pytest.param(None, "steps", id="null-as-the-steps"),
        pytest.param([waiting_step(repository=ANOTHER_REPOSITORY)], "steps", id="a-step-of-a-repository-not-read"),
        pytest.param([waiting_step(), waiting_step(step="Noch einmal")], "steps", id="two-steps-of-one-item"),
        pytest.param(
            [waiting_step(item=number) for number in range(1, MOST_ENTRIES + 2)],
            "steps",
            id="more-steps-than-the-most",
        ),
    ],
)
def test_a_report_with_a_refused_step_changes_nothing_and_echoes_no_text_of_it(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    capsys: pytest.CaptureFixture[str],
    steps: list[JsonValue] | None,
    named: str,
) -> None:
    answers: list[Relayed[ToolOutcome]] = []
    seed_a_held_step(migrated_database)
    held_before, steps_before = cards_and_reports_held(migrated_database), steps_held(migrated_database)
    capsys.readouterr()

    arguments = report_arguments(read=[CARD_REPOSITORY], steps=steps)

    def report(port: int) -> None:
        answers.append(tool_relayed(issuer, mcp_url, port, "report_waiting", arguments))

    serve_on_loopback(build_directory, issuer, report, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert answer.answer.is_error
    assert f"{named} (" in answer.answer.content
    told = answer.answer.content + capsys.readouterr().out
    assert not any(text in told for text in (STEP_LINE, STEP_PURPOSE, STEP_EXPECTED, STEP_PASTE, "schluessel"))
    assert cards_and_reports_held(migrated_database) == held_before
    assert steps_held(migrated_database) == steps_before


def test_a_later_report_replaces_the_one_board_kept(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    seat_the_agent(migrated_database)
    seed_report(
        migrated_database,
        AGENT_SUBJECT,
        listeners=["listener-before"],
        incomplete=[{"repository": ANOTHER_REPOSITORY}],
        reported_at=datetime.now(UTC) - timedelta(days=1),
    )
    before = datetime.now(UTC)

    a_report_sent(build_directory, issuer, mcp_url, report_arguments(), (LISTENER,))

    [(account_id, reported_at, *kept)] = reports_held(migrated_database)
    assert (account_id, kept) == (AGENT_SUBJECT, [[], [LISTENER], [CONCERNED]])
    assert before <= reported_at


def cards_and_reports_held(database: ScratchDatabase) -> tuple[object, object]:
    return database.rows(CARDS_HELD), reports_held(database)


def seeded_with_a_report(database: ScratchDatabase, *, seated: bool) -> tuple[object, object]:
    """The agent's card and its earlier report, the agent seated when `seated`, as the store then holds them."""
    if seated:
        seat_the_agent(database)
    else:
        seed_account(database, AGENT_SUBJECT, kind=AccountKind.AGENT)
    seed_card(database, AGENT_SUBJECT, item=1)
    seed_report(database, AGENT_SUBJECT, listeners=[LISTENER])
    return cards_and_reports_held(database)


@pytest.mark.parametrize(
    ("seated", "token_claims", "arguments", "meta", "refusal"),
    [
        pytest.param(
            False,
            None,
            report_arguments(read=[CARD_REPOSITORY]),
            people_meta(),
            RelayedCallRefusal.NOT_HELD,
            id="an-account-without-a-seat",
        ),
        pytest.param(
            True,
            None,
            report_arguments(read=[CARD_REPOSITORY]),
            None,
            ToolOutcome(no_call_meta_text("report_waiting"), is_error=True),
            id="no-call-meta",
        ),
        pytest.param(
            True,
            {"sub": PERSON_SUBJECT, "azp": MCP_CLIENT_ID, "groups": [LOGIN_GROUP, MCP_GROUP]},
            report_arguments(read=[CARD_REPOSITORY]),
            people_meta(),
            RelayedCallRefusal.NOT_AN_AGENT_ACCOUNT,
            id="a-persons-token",
        ),
        pytest.param(
            True,
            None,
            report_arguments(read=[CARD_REPOSITORY]),
            people_meta(told_present=()),
            RelayedCallRefusal.AUDIENCE_CHANGED,
            id="told-a-present-that-misses-someone",
        ),
    ],
)
def test_a_refused_report_removes_no_card_and_keeps_no_report(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    seated: bool,
    token_claims: dict[str, object] | None,
    arguments: JsonObject,
    meta: CallMeta | None,
    refusal: RelayedCallRefusal | ToolOutcome,
) -> None:
    answers: list[object] = []
    held_before = seeded_with_a_report(migrated_database, seated=seated)
    if token_claims is not None:
        seed_account(migrated_database, PERSON_SUBJECT)

    def report(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT, token_claims)
        answers.append(tool_called_by(port, mcp_url, token, "report_waiting", arguments, meta))

    serve_on_loopback(build_directory, issuer, report, **everyone_agrees(LISTENER, AGENT_OWNER))

    assert answers == [refusal]
    assert cards_and_reports_held(migrated_database) == held_before


def a_waiting_card(**changes: str | int | None) -> list[JsonObject]:
    return [{**waiting_for(1)[0], **changes}]


@pytest.mark.parametrize(
    ("changes", "named"),
    [
        pytest.param({"account": ANOTHER_AGENT}, "[key]", id="an-argument-that-names-an-account"),
        pytest.param({"place": "elsewhere"}, "place", id="a-place-other-than-the-centre"),
        pytest.param({"place": 7}, "place", id="no-text-as-the-place"),
        pytest.param({"waiting": LEFT_OUT}, "waiting", id="waiting-left-out"),
        pytest.param({"incomplete": LEFT_OUT}, "incomplete", id="incomplete-left-out"),
        pytest.param({"waiting": "everything"}, "waiting", id="waiting-is-no-list"),
        pytest.param({"incomplete": {"repository": CARD_REPOSITORY}}, "incomplete", id="incomplete-is-no-list"),
        pytest.param(
            {"waiting": [{"repository": CARD_REPOSITORY, "item": 1}]}, "waiting.0.card_hash", id="a-card-without-a-hash"
        ),
        pytest.param({"incomplete": [{"item": 1}]}, "incomplete.0.repository", id="a-gap-without-a-repository"),
        pytest.param({"waiting": a_waiting_card(item=0)}, "waiting.0.item", id="a-cards-item-below-one"),
        pytest.param({"waiting": a_waiting_card(item=None)}, "waiting.0.item", id="a-cards-item-null"),
        pytest.param(
            {"incomplete": [{"repository": CARD_REPOSITORY, "item": 0}]},
            "incomplete.0.item",
            id="a-gaps-item-below-one",
        ),
        pytest.param(
            {"incomplete": [{"repository": CARD_REPOSITORY, "item": None}]},
            "incomplete.0.item",
            id="a-gaps-item-null",
        ),
        pytest.param({"waiting": a_waiting_card(repository=" ")}, "waiting.0.repository", id="a-blank-repository"),
        pytest.param({"waiting": a_waiting_card(card_hash="")}, "waiting.0.card_hash", id="a-blank-hash"),
        pytest.param(
            {"waiting": a_waiting_card(repository="owner/a\x00")}, "waiting.0.repository", id="a-nul-character"
        ),
        pytest.param({"read": LEFT_OUT}, "read", id="read-left-out"),
        pytest.param({"read": "everything"}, "read", id="read-is-no-list"),
        pytest.param({"read": [" "]}, "read.0", id="a-blank-repository-read"),
        pytest.param({"read": [None]}, "read.0", id="a-null-repository-read"),
        pytest.param({"read": ["owner/a\x00"]}, "read.0", id="a-nul-character-in-a-repository-read"),
        pytest.param({"waiting": waiting_for(1) * (MOST_ENTRIES + 1)}, "waiting", id="more-cards-than-the-most"),
        pytest.param(
            {"incomplete": [{"repository": ANOTHER_REPOSITORY}] * (MOST_ENTRIES + 1)},
            "incomplete",
            id="more-gaps-than-the-most",
        ),
        pytest.param({"read": [CARD_REPOSITORY] * (MOST_ENTRIES + 1)}, "read", id="more-repositories-than-the-most"),
    ],
)
def test_a_report_with_malformed_arguments_names_the_field_removes_no_card_and_keeps_no_report(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    changes: JsonObject,
    named: str,
) -> None:
    answers: list[Relayed[ToolOutcome]] = []
    held_before = seeded_with_a_report(migrated_database, seated=True)

    changed = {**report_arguments(read=[CARD_REPOSITORY]), **changes}
    arguments = {name: value for name, value in changed.items() if value is not LEFT_OUT}

    def report(port: int) -> None:
        answers.append(tool_relayed(issuer, mcp_url, port, "report_waiting", arguments))

    serve_on_loopback(build_directory, issuer, report, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert answer.answer.is_error
    assert f"{named} (" in answer.answer.content
    for value in ("owner/", "elsewhere", ANOTHER_AGENT):
        assert value not in answer.answer.content
    assert cards_and_reports_held(migrated_database) == held_before


KEEPING_CALLS = [
    pytest.param("ask", ask_arguments(), id="ask"),
    pytest.param("report_waiting", report_arguments(read=[CARD_REPOSITORY]), id="report"),
]


def the_people_client(port: int) -> httpx2.Client:
    """A client of the people routes of the app served on `port`."""
    return httpx2.Client(base_url=PUBLIC_ORIGIN, transport=ToLoopbackSync(port), timeout=WAIT_SECONDS)


def rows_naming(database: ScratchDatabase, subject: str) -> list[object]:
    """The cards and reports whose listeners name `subject`."""
    with database.connect() as connection:
        return [
            *connection.execute("SELECT item FROM cards WHERE %s = ANY (listeners)", [subject]),
            *connection.execute("SELECT account_id FROM card_reports WHERE %s = ANY (listeners)", [subject]),
        ]


@pytest.mark.parametrize(("tool", "arguments"), KEEPING_CALLS)
def test_after_the_owners_erase_a_keeping_call_is_refused_not_held_and_nothing_names_her(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    tool: str,
    arguments: JsonObject,
) -> None:
    answers: list[object] = []
    dry_runs: list[object] = []
    seat_the_agent(migrated_database)
    seed_card(migrated_database, AGENT_SUBJECT, item=1, listeners=[AGENT_OWNER])
    seed_card(migrated_database, AGENT_SUBJECT, item=2, listeners=[LISTENER])
    seed_report(migrated_database, AGENT_SUBJECT, listeners=[AGENT_OWNER])

    def erase_then_call(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        with the_people_client(port) as people:
            assert erase(people, AGENT_OWNER, people_token(issuer)).status_code == HTTPStatus.OK
            meta = people_meta(listeners=(AGENT_OWNER,))
            answers.append(tool_called_by(port, mcp_url, token, tool, arguments, meta))
            dry_runs.append(erase(people, AGENT_OWNER, people_token(issuer), dry_run=True).json())

    serve_on_loopback(build_directory, issuer, erase_then_call, **everyone_agrees(LISTENER, AGENT_OWNER))

    assert answers == [RelayedCallRefusal.NOT_HELD]
    assert dry_runs == [counted(AGENT_OWNER, dry_run=True, sessions=0, accounts=0)]
    assert rows_naming(migrated_database, AGENT_OWNER) == []
    assert migrated_database.rows(CARDS_HELD) == [(CARD_REPOSITORY, 2, AGENT_SUBJECT)]


@pytest.mark.parametrize(
    ("tool", "arguments", "written"),
    [
        pytest.param("ask", ask_arguments(), {"cards": 1, "kept_by_others": 1}, id="ask"),
        pytest.param(
            "report_waiting", report_arguments(), {"card_reports": 1, "reports_kept_by_others": 1}, id="report"
        ),
    ],
)
def test_the_owners_erase_waits_for_a_running_keeping_call_and_deletes_what_it_wrote(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    tool: str,
    arguments: JsonObject,
    written: dict[str, int],
) -> None:
    answers: list[ToolOutcome | Relayed[ToolOutcome] | RelayedCallRefusal] = []
    erasures: list[Response] = []
    seat_the_agent(migrated_database)

    def call_and_erase(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        meta = meta_of_the_present(port, mcp_url, token, (AGENT_OWNER,))
        with ThreadPoolExecutor(max_workers=2) as pool, the_people_client(port) as people:
            with migrated_database.connect() as holder, holder.transaction():
                holder.execute("SELECT account_id FROM centre_seats FOR UPDATE")
                call = pool.submit(tool_called_by, port, mcp_url, token, tool, arguments, meta)
                wait_for(lambda: migrated_database.waiting_for_a_lock() == 1)
                erasure = pool.submit(erase, people, AGENT_OWNER, people_token(issuer))
                wait_for(lambda: migrated_database.waiting_for_a_lock() == 2)
            answers.append(call.result(WAIT_SECONDS))
            erasures.append(erasure.result(WAIT_SECONDS))

    serve_on_loopback(build_directory, issuer, call_and_erase, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert isinstance(answer, Relayed)
    assert not answer.answer.is_error, answer.answer.content
    [erasure] = erasures
    assert erasure.json() == counted(AGENT_OWNER, dry_run=False, sessions=0, accounts=1, stays=1, **written)
    assert rows_naming(migrated_database, AGENT_OWNER) == []


@pytest.mark.parametrize(("tool", "arguments"), KEEPING_CALLS)
def test_a_keeping_call_whose_stay_ends_before_its_write_writes_nothing(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    tool: str,
    arguments: JsonObject,
) -> None:
    answers: list[ToolOutcome | Relayed[ToolOutcome] | RelayedCallRefusal] = []
    seat_the_agent(migrated_database)

    def call_while_the_stay_ends(port: int) -> None:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
        meta = meta_of_the_present(port, mcp_url, token)
        with ThreadPoolExecutor(max_workers=1) as pool:
            with migrated_database.connect() as ending, ending.transaction():
                # The guard still reads the seat: its end is not committed yet.
                ending.execute("DELETE FROM centre_seats")
                call = pool.submit(tool_called_by, port, mcp_url, token, tool, arguments, meta)
                wait_for(lambda: migrated_database.waiting_for_a_lock() == 1)
            answers.append(call.result(WAIT_SECONDS))

    serve_on_loopback(build_directory, issuer, call_while_the_stay_ends, **everyone_agrees(LISTENER, AGENT_OWNER))

    [answer] = answers
    assert isinstance(answer, Relayed)
    assert answer.answer.is_error, answer.answer.content
    assert cards_and_reports_held(migrated_database) == ([], [])


def while_the_write_runs(database: ScratchDatabase, send_away: Callable[[], Response]) -> Response:
    """The answer to a send-away that meets a keeping write which commits while the send-away waits for it."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        with database.connect() as write, write.transaction():
            write.execute(HOLD_THE_SEAT_AS_A_KEEPING_WRITE)
            answer: Future[Response] = pool.submit(send_away)
            wait_for(lambda: database.waiting_for_a_lock() == 1)
        return answer.result(WAIT_SECONDS)


def past_the_lock_timeout(database: ScratchDatabase, send_away: Callable[[], Response]) -> Response:
    """The answer to a send-away that meets a keeping write which outlasts the store's lock timeout."""
    with database.connect() as write, write.transaction():
        write.execute(HOLD_THE_SEAT_AS_A_KEEPING_WRITE)
        return send_away()


@pytest.mark.parametrize(
    ("meeting", "status", "seated"),
    [
        pytest.param(while_the_write_runs, HTTPStatus.OK, [], id="waits-for-the-write-and-ends-the-stay"),
        pytest.param(
            past_the_lock_timeout,
            HTTPStatus.CONFLICT,
            [AGENT_SUBJECT],
            id="past-the-lock-timeout-answers-try-again-and-the-seat-stands",
        ),
    ],
)
def test_a_send_away_that_meets_a_keeping_write(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    meeting: Callable[[ScratchDatabase, Callable[[], Response]], Response],
    status: HTTPStatus,
    seated: list[str],
) -> None:
    def send_away(centre: ServedCentre) -> None:
        seat_account(AGENT_SUBJECT, owner=OWNER, name=AGENT_NAME, admitted=(VIEWER, OWNER))
        # The page's fetch sets no limit; the client's own is as short as the store's lock timeout.
        centre.viewer.timeout = WAIT_SECONDS

        answer = meeting(migrated_database, centre.send_away)

        assert (answer.status_code, list(the_seats_hold())) == (status, seated)
        assert status == HTTPStatus.OK or answer.json() == {"refusal": "try-again"}

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, send_away, **everyone_agrees(VIEWER, OWNER))
