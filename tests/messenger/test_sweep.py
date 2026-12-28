"""The sweep over a member session and an inbox the test supplies: when the next one starts, what ends one before aco is
read, before a card is asked or before the report, and what a failure does to the loop."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, NoReturn, cast

import pytest
from agents.mcp_client import GrantedToken, KeptToken
from agents.mcp_client.results import Relayed
from agents.member import (
    Invitation,
    MemberStanding,
    Party,
    PartyKind,
    PlaceWindow,
    RelayedCallRefusal,
    Standing,
    StandingState,
)
from agents.member_outcomes import StatusFailure, Unreachable
from agents.tools import ToolOutcome
from agents.turn import Principal
from logline.testing import captured
from pydantic import SecretStr

from board.messenger.inbox import Inbox, Line, Step, Stopped
from board.messenger.outage import MessengerEndedError
from board.messenger.sweep import keep_reporting
from board.tool_contract import ASK, CARD_HASH_DIFFERS, REPORT_FRESH_FOR, REPORT_WAITING, STEPS_ARGUMENT
from board.web.ask import ask_tool
from board.web.centre import CENTRE
from board.web.report import report_tool
from tests.support.aco_stand_in import step_row
from tests.support.card import card_line
from tests.support.mcp import AGENT_SUBJECT, resource_token
from tests.support.messenger import THE_INTERVAL_SECONDS, SweepWait, SweptEnoughError, sweep_stops
from tests.support.sign_in import ISSUER_URL

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from agents.member import CallMeta, PlaceRef
    from agents.tools import ToolDeclaration
    from agents.turn import JsonObject
    from logline.testing import LogStream
    from webauth.testing import FakeIssuer

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored")]

# The least time between the end of a sweep and the next start, which spares aco's forge calls.
LEAST_PAUSE_SECONDS = 60
SEATED = MemberStanding(standings=(Standing(place=CENTRE, state=StandingState.ACTIVE),))
SOMEONE = Party(principal=Principal(iss=ISSUER_URL, sub="a-person"), kind=PartyKind.PERSON)
WINDOW = PlaceWindow(generation="a-stay", starts_at=1, entries=(), present=(SOMEONE,))
TWO_LINES = Inbox(
    lines=(Line("owner/a", 7, card_line()), Line("owner/a", 8, card_line())), read=("owner/a",), gaps=(), steps=()
)
NO_LINE = Inbox(lines=(), read=("owner/a",), gaps=(), steps=())


async def _never_reached(**_given: object) -> NoReturn:
    raise AssertionError("the scripted session answers, not Board")


def _never_asked_the_time() -> NoReturn:
    raise AssertionError("the scripted session answers, not Board")


def board_declares() -> tuple[ToolDeclaration, ...]:
    """`ask` and `report_waiting` as Board's server declares them."""
    return (ask_tool(_never_reached).declaration, report_tool(_never_reached, _never_asked_the_time).declaration)


type Answer = Callable[[str, JsonObject], Relayed[ToolOutcome] | RelayedCallRefusal]


def ok(answer: object) -> Relayed[ToolOutcome]:
    return Relayed(ToolOutcome(json.dumps(answer), is_error=False), guarded=True)


def keeps_and_reports(name: str, arguments: JsonObject) -> Relayed[ToolOutcome] | RelayedCallRefusal:
    """What a Board that keeps every card and report answers."""
    if name == REPORT_WAITING:
        return ok({"removed": 0})
    return ok({"card_hash": arguments["card_hash"], "written": True})


@dataclass
class ScriptedSession:
    """A member session whose standing, tools, window and answers the test sets; `calls` names what was asked of it."""

    standing: MemberStanding | Exception = SEATED
    tools: tuple[ToolDeclaration, ...] = field(default_factory=board_declares)
    window: PlaceWindow | None = WINDOW
    answer: Answer = keeps_and_reports
    calls: list[str] = field(default_factory=list[str])

    async def read_standing(self) -> MemberStanding:
        self.calls.append("standing")
        if isinstance(self.standing, Exception):
            raise self.standing
        return self.standing

    async def declared_tools(self) -> tuple[ToolDeclaration, ...]:
        self.calls.append("tools")
        return self.tools

    async def read_place(self, place: PlaceRef) -> PlaceWindow | None:
        self.calls.append("window")
        return self.window

    async def invoke(
        self, name: str, arguments: JsonObject, *, meta: CallMeta
    ) -> Relayed[ToolOutcome] | RelayedCallRefusal:
        self.calls.append(name)
        return self.answer(name, arguments)


@dataclass
class Sweeps:
    """The sweep loop over `session`, whose reads of the inbox answer `inbox` and take `read_seconds` of its clock."""

    token: str
    session: ScriptedSession = field(default_factory=ScriptedSession)
    inbox: Inbox | Stopped = NO_LINE
    read_seconds: float = 0
    now: float = 0.0
    starts: list[float] = field(default_factory=list[float])

    def run(self, sweeps: int = 1) -> tuple[SweepWait, LogStream]:
        """Runs the loop for `sweeps` sweeps; its wait passes on the clock."""

        def clock() -> float:
            return self.now

        def passed(seconds: float) -> None:
            self.now += seconds

        async def read() -> Inbox | Stopped:
            self.session.calls.append("read")
            self.starts.append(self.now)
            self.now += self.read_seconds
            return self.inbox

        async def grant() -> GrantedToken:
            return GrantedToken(SecretStr(self.token), lifetime_seconds=3600)

        @asynccontextmanager
        async def opened(_url: str, _bearer: object) -> AsyncGenerator[ScriptedSession]:
            yield self.session

        wait = SweepWait(sweeps, passed)
        token = KeptToken(grant, clock=clock)
        loop = keep_reporting(
            "http://board.test/mcp", token, "agent-babbage", read=read, wait=wait, clock=clock, open_session=opened
        )
        with captured("board-messenger") as lines, pytest.raises(SweptEnoughError):
            asyncio.run(loop)
        return wait, lines


@pytest.fixture
def sweeps(issuer: FakeIssuer, mcp_url: str) -> Sweeps:
    return Sweeps(resource_token(issuer, mcp_url, AGENT_SUBJECT))


def reported(lines: LogStream) -> int:
    return len(lines.events("messenger.reported"))


@pytest.mark.parametrize(
    ("read_seconds", "between_starts"),
    [
        pytest.param(0, THE_INTERVAL_SECONDS, id="an-instant-sweep-starts-the-next-an-interval-after-it-started"),
        pytest.param(30, THE_INTERVAL_SECONDS, id="a-short-sweep-leaves-the-starts-an-interval-apart"),
        pytest.param(90, 90 + LEAST_PAUSE_SECONDS, id="a-long-sweep-is-followed-by-the-least-pause"),
        pytest.param(900, 900 + LEAST_PAUSE_SECONDS, id="a-sweep-longer-than-the-interval-too"),
    ],
)
def test_the_next_sweep_starts_an_interval_after_the_last_start_and_never_sooner_than_the_least_pause(
    sweeps: Sweeps, read_seconds: float, between_starts: float
) -> None:
    sweeps.read_seconds = read_seconds

    sweeps.run(sweeps=3)

    assert [later - earlier for earlier, later in zip(sweeps.starts, sweeps.starts[1:], strict=False)] == [
        between_starts,
        between_starts,
    ]


def test_three_intervals_fit_into_the_time_a_report_is_fresh(sweeps: Sweeps) -> None:
    wait, _lines = sweeps.run()

    [interval] = wait.waited
    assert 3 * interval <= REPORT_FRESH_FOR.total_seconds()
    assert interval >= LEAST_PAUSE_SECONDS


def without_the_argument(name: str, argument: str) -> tuple[ToolDeclaration, ...]:
    def cut(tool: ToolDeclaration) -> ToolDeclaration:
        if tool.name != name:
            return tool
        properties = {key: value for key, value in tool.parameters["properties"].items() if key != argument}
        return tool.model_copy(update={"parameters": {**tool.parameters, "properties": properties}, "facts": None})

    return tuple(cut(tool) for tool in board_declares())


@pytest.mark.parametrize(
    "tools",
    [
        pytest.param((), id="neither-tool"),
        pytest.param(board_declares()[:1], id="no-report-waiting"),
        pytest.param(board_declares()[1:], id="no-ask"),
        pytest.param(without_the_argument(ASK, "card_hash"), id="an-ask-that-takes-no-card-hash"),
    ],
)
def test_a_board_that_is_too_old_ends_the_sweep_before_aco_is_read(
    sweeps: Sweeps, tools: tuple[ToolDeclaration, ...]
) -> None:
    sweeps.session.tools = tools

    _wait, lines = sweeps.run()

    assert sweeps.session.calls == ["standing", "tools"]
    assert sweep_stops(lines) == ["board_too_old"]


INVITED = Standing(
    place=CENTRE,
    state=StandingState.INVITED,
    invitation=Invitation(id="an-invitation", epoch=0, expires_at=datetime(2026, 12, 1, tzinfo=UTC)),
)


@pytest.mark.parametrize(
    "standings",
    [pytest.param((), id="no-standing"), pytest.param((INVITED,), id="only-invited")],
)
def test_an_account_that_is_not_seated_ends_the_sweep_before_the_tools_are_read(
    sweeps: Sweeps, standings: tuple[Standing, ...]
) -> None:
    sweeps.session.standing = MemberStanding(standings=standings)

    _wait, lines = sweeps.run()

    assert sweeps.session.calls == ["standing"]
    assert sweep_stops(lines) == ["not_seated"]


def test_with_no_line_the_window_is_still_read_before_the_report(sweeps: Sweeps) -> None:
    _wait, lines = sweeps.run()

    assert sweeps.session.calls == ["standing", "tools", "read", "window", REPORT_WAITING]
    assert reported(lines) == 1


@pytest.mark.parametrize(
    "window",
    [
        pytest.param(None, id="the-window-is-not-shown"),
        pytest.param(PlaceWindow(generation="a-stay", starts_at=1, entries=()), id="it-states-no-present"),
    ],
)
def test_a_seated_place_without_a_window_of_who_is_present_ends_the_sweep_with_nothing_sent(
    sweeps: Sweeps, window: PlaceWindow | None
) -> None:
    sweeps.session.window, sweeps.inbox = window, TWO_LINES

    _wait, lines = sweeps.run()

    assert sweeps.session.calls == ["standing", "tools", "read", "window"]
    assert sweep_stops(lines) == ["not_held"]


def refusing(tool: str, refusal: RelayedCallRefusal) -> Answer:
    def answer(name: str, arguments: JsonObject) -> Relayed[ToolOutcome] | RelayedCallRefusal:
        return refusal if name == tool else keeps_and_reports(name, arguments)

    return answer


@pytest.mark.parametrize("refusal", list(RelayedCallRefusal))
@pytest.mark.parametrize(
    ("tool", "inbox", "sent"),
    [
        pytest.param(ASK, TWO_LINES, [ASK], id="on-an-ask"),
        pytest.param(REPORT_WAITING, NO_LINE, [REPORT_WAITING], id="on-the-report"),
    ],
)
def test_a_refusal_of_the_relayed_call_itself_ends_the_sweep_without_a_report(
    sweeps: Sweeps, refusal: RelayedCallRefusal, tool: str, inbox: Inbox, sent: list[str]
) -> None:
    sweeps.session.answer, sweeps.inbox = refusing(tool, refusal), inbox

    _wait, lines = sweeps.run()

    assert [call for call in sweeps.session.calls if call in {ASK, REPORT_WAITING}] == sent
    assert sweep_stops(lines) == [refusal.value]
    assert reported(lines) == 0


@pytest.mark.parametrize(
    ("outcome", "code"),
    [
        pytest.param(ToolOutcome("not JSON", is_error=False), "unusable", id="no-json-is-unusable"),
        pytest.param(ToolOutcome('{"card_hash": "abc"}', is_error=False), "unusable", id="no-written-is-unusable"),
        pytest.param(
            ToolOutcome(json.dumps({"card_hash": "f" * 64, "written": True}), is_error=False),
            "hash_differs",
            id="kept-under-another-hash-is-hash-differs",
        ),
        pytest.param(
            ToolOutcome(CARD_HASH_DIFFERS, is_error=True), "hash_differs", id="refused-for-its-hash-is-hash-differs"
        ),
    ],
)
def test_an_ask_board_does_not_confirm_names_its_item_and_the_rest_is_reported(
    sweeps: Sweeps, outcome: ToolOutcome, code: str
) -> None:
    sent: list[JsonObject] = []

    def answer(name: str, arguments: JsonObject) -> Relayed[ToolOutcome] | RelayedCallRefusal:
        sent.append(arguments)
        if name == ASK and arguments["item"] == 7:
            return Relayed(outcome, guarded=True)
        return keeps_and_reports(name, arguments)

    sweeps.session.answer, sweeps.inbox = answer, TWO_LINES

    _wait, lines = sweeps.run()

    report = sent[-1]
    assert [card["item"] for card in cast("list[dict[str, object]]", report["waiting"])] == [8]
    assert report["incomplete"] == [{"repository": "owner/a", "item": 7}]
    assert [line["code"] for line in lines.events("messenger.card_not_kept")] == [code]


def test_a_report_board_answers_with_a_tool_error_is_logged_by_code_alone_and_the_next_sweep_reports(
    sweeps: Sweeps,
) -> None:
    errors = [Relayed(ToolOutcome("the store said something", is_error=True), guarded=True)]

    def answer(name: str, arguments: JsonObject) -> Relayed[ToolOutcome] | RelayedCallRefusal:
        return errors.pop() if errors else keeps_and_reports(name, arguments)

    sweeps.session.answer = answer

    _wait, lines = sweeps.run(sweeps=2)

    assert sweep_stops(lines) == ["report_refused"]
    assert reported(lines) == 1
    assert "the store said something" not in lines.text()


def test_an_outage_inside_a_sweep_is_logged_and_the_next_sweep_goes_on(sweeps: Sweeps) -> None:
    sweeps.session.standing = Unreachable("a made up reason")

    wait, lines = sweeps.run(sweeps=2)

    assert sweep_stops(lines) == ["network", "network"]
    assert len(wait.waited) == 2


def test_an_outage_on_an_ask_ends_the_sweep_without_a_report_and_the_next_sweep_reports(sweeps: Sweeps) -> None:
    outages = [Unreachable("a made up reason")]

    def answer(name: str, arguments: JsonObject) -> Relayed[ToolOutcome] | RelayedCallRefusal:
        if outages:
            raise outages.pop()
        return keeps_and_reports(name, arguments)

    sweeps.session.answer, sweeps.inbox = answer, TWO_LINES

    _wait, lines = sweeps.run(sweeps=2)

    assert [call for call in sweeps.session.calls if call in {ASK, REPORT_WAITING}] == [ASK, ASK, ASK, REPORT_WAITING]
    assert sweep_stops(lines) == ["network"]
    assert lines.events("messenger.card_not_kept") == []


def test_a_failure_no_wait_mends_outside_an_ask_ends_the_messenger(sweeps: Sweeps) -> None:
    sweeps.session.standing = StatusFailure(HTTPStatus.FORBIDDEN)

    with pytest.raises(MessengerEndedError, match="to Board failed with http_403"):
        sweeps.run()


def test_an_inbox_that_stops_the_sweep_logs_its_code_and_count_and_sends_nothing(sweeps: Sweeps) -> None:
    sweeps.inbox = Stopped("too_many", 1001)

    _wait, lines = sweeps.run()

    assert sweeps.session.calls == ["standing", "tools", "read"]
    assert [(line["code"], line["count"]) for line in lines.events("messenger.sweep_stopped")] == [("too_many", 1001)]


def a_step(item: int, **changes: str) -> Step:
    return Step("owner/a", item, {**step_row(item), **changes})


def sent_step(item: int) -> dict[str, object]:
    """`a_step(item)` as the report sends it."""
    printed = step_row(item)
    return {
        "repository": "owner/a",
        "item": item,
        "step": printed["step"],
        "since": printed["since"],
        "asked_by": "a",
        "purpose": printed["purpose"],
        "paste": printed["paste"],
        "expected": printed["expected"],
    }


def with_steps(*steps: Step) -> Inbox:
    return Inbox(lines=(), read=("owner/a",), gaps=(), steps=steps)


def reports_of(sweeps: Sweeps) -> list[JsonObject]:
    """The list that takes each report `sweeps` sends to a Board that keeps it."""
    reports: list[JsonObject] = []

    def answer(name: str, arguments: JsonObject) -> Relayed[ToolOutcome] | RelayedCallRefusal:
        if name == REPORT_WAITING:
            reports.append(arguments)
        return keeps_and_reports(name, arguments)

    sweeps.session.answer = answer
    return reports


def test_the_report_carries_the_steps_and_their_count_is_logged(sweeps: Sweeps) -> None:
    sweeps.inbox = with_steps(a_step(9), a_step(10))
    reports = reports_of(sweeps)

    _wait, lines = sweeps.run()

    [report] = reports
    assert report[STEPS_ARGUMENT] == [sent_step(9), sent_step(10)]
    assert report["incomplete"] == []
    assert [line["steps"] for line in lines.events("messenger.reported")] == [2]


def test_a_board_that_declares_no_steps_is_sent_none_and_still_reported_to(sweeps: Sweeps) -> None:
    sweeps.session.tools = without_the_argument(REPORT_WAITING, STEPS_ARGUMENT)
    sweeps.inbox = with_steps(a_step(9))
    reports = reports_of(sweeps)

    _wait, lines = sweeps.run()

    [report] = reports
    assert STEPS_ARGUMENT not in report
    assert report["incomplete"] == []
    assert lines.events("messenger.step_not_kept") == []
    assert [line["steps"] for line in lines.events("messenger.reported")] == [0]


def test_a_step_that_is_not_sent_names_its_item_and_no_text_of_it_is_logged(sweeps: Sweeps) -> None:
    refused = a_step(9, paste="a hidden \u202e command")
    sweeps.inbox = with_steps(refused, a_step(10))
    reports = reports_of(sweeps)

    _wait, lines = sweeps.run()

    [report] = reports
    assert report[STEPS_ARGUMENT] == [sent_step(10)]
    assert report["incomplete"] == [{"repository": "owner/a", "item": 9}]
    [not_kept] = lines.events("messenger.step_not_kept")
    assert (not_kept["repository"], not_kept["item"], not_kept["code"]) == ("owner/a", 9, "refused")
    texts = [value for value in refused.printed.values() if isinstance(value, str) and " " in value]
    assert [text for text in texts if text in lines.text()] == []
