"""The sweep against the front of `board serve` over a migrated database: what a waiting line becomes on the Decisions
view of the account's owner and of nobody else, what a later sweep removes, keeps and names, and what a failure on the
way leaves of the earlier report."""

import asyncio
from contextlib import ExitStack, asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from http import HTTPStatus
from typing import TYPE_CHECKING, cast

import pytest
from agents.mcp_client import GrantedToken, KeptToken, open_member_session
from logline.testing import captured
from pydantic import SecretStr

from board.messenger.account import seconds_since_boot
from board.messenger.inbox import Inbox, Stopped, inbox_of, read_inbox
from board.messenger.sweep import keep_reporting
from board.tool_contract import ASK, MOST_ENTRIES, REPORT_WAITING
from board.web.centre import FirstList
from board.web.commands import STEPS_PATH
from board.web.decisions import CARDS_PATH
from tests.support.aco_stand_in import aco_stand_in, inbox_answer, item_row, repository_read, step_row
from tests.support.calling import (
    OWNER,
    ListHolder,
    a_list_of,
    everyone_agrees,
    serve_signed_in,
    signed_in,
    the_owner_leaves,
)
from tests.support.card import ASKED_BY, card, card_line, card_line_of_a_newer_aco
from tests.support.loopback import ToLoopback
from tests.support.mcp import AGENT_SUBJECT, resource_token, seat_the_agent
from tests.support.messenger import (
    THE_INTERVAL_SECONDS,
    SweepWait,
    SweptEnoughError,
    sweep_stops,
)
from tests.support.people import reports_held, seed_account
from tests.support.serve import serve_on_loopback
from tests.support.sign_in import LOGIN_GROUP
from tests.support.stallable_proxy import stallable_proxy
from tests.support.waiting import WAIT_SECONDS

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Sequence
    from contextlib import AbstractAsyncContextManager
    from pathlib import Path

    import httpx2
    from agents.mcp_client import MemberSession
    from agents.mcp_client.results import Relayed
    from agents.member import CallMeta, MemberStanding, PlaceRef, PlaceWindow, RelayedCallRefusal
    from agents.tools import ToolDeclaration, ToolOutcome
    from agents.turn import JsonObject
    from logline.testing import LogStream
    from webauth.testing import FakeIssuer

    from board.web.centre import ListNow
    from tests.support.scratch_database import ScratchDatabase

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]

SECOND = "second-person"
NEWCOMER = "third-person"
CARDS_HELD = "SELECT repository, item, listeners, concerned FROM cards ORDER BY repository, item"


def waiting_line(item: int) -> JsonObject:
    """A line of its own for the item: a card whose text names the item."""
    return card_line(text=f"Ein erfundener Satz zu Punkt {item}.")


def repository(name: str, *items: int, unread: Sequence[int] = (), steps: Sequence[int] = ()) -> dict[str, object]:
    """A repository read in full, each of `items` with one waiting line and each of `steps` with a step."""
    rows = [item_row(item, waiting_line(item)) for item in items]
    return repository_read(name, *rows, unread=unread, steps=[step_row(item) for item in steps])


THE_FIRST_INBOX = inbox_answer(repository("owner/a", 7, 8), repository("owner/b", 3))
ALL_THREE = [("owner/a", 7), ("owner/a", 8), ("owner/b", 3)]


@dataclass
class Watched:
    """A member session that keeps what was called and told, and runs `before` ahead of each call of a tool."""

    session: MemberSession
    before: Callable[[str, JsonObject], None]
    calls: list[tuple[str, JsonObject, CallMeta]]
    windows: list[PlaceWindow | None]

    async def read_standing(self) -> MemberStanding:
        return await self.session.read_standing()

    async def declared_tools(self) -> tuple[ToolDeclaration, ...]:
        return await self.session.declared_tools()

    async def read_place(self, place: PlaceRef) -> PlaceWindow | None:
        self.windows.append(await self.session.read_place(place))
        return self.windows[-1]

    async def invoke(
        self, name: str, arguments: JsonObject, *, meta: CallMeta
    ) -> Relayed[ToolOutcome] | RelayedCallRefusal:
        self.calls.append((name, arguments, meta))
        await asyncio.to_thread(self.before, name, arguments)
        return await self.session.invoke(name, arguments, meta=meta)


def nothing_happens(_name: str, _arguments: JsonObject) -> None:
    return None


@dataclass
class Board:
    """The app served on loopback, the agent seated, its owner and a second person signed in."""

    database: ScratchDatabase
    issuer: FakeIssuer
    mcp_url: str
    port: int
    people: dict[str, httpx2.Client]
    before: Callable[[str, JsonObject], None] = nothing_happens
    calls: list[tuple[str, JsonObject, CallMeta]] = field(default_factory=lambda: [])
    windows: list[PlaceWindow | None] = field(default_factory=lambda: [])
    claims: list[dict[str, object]] = field(default_factory=lambda: [])
    sharing_list: ListHolder = field(default_factory=lambda: ListHolder(None))
    first_list_awaited: list[bool] = field(default_factory=lambda: [])

    def token(self) -> KeptToken:
        """The account's token; each grant takes the next of `claims`, and after them none."""

        async def grant() -> GrantedToken:
            claims = self.claims.pop(0) if self.claims else {}
            token = resource_token(self.issuer, self.mcp_url, AGENT_SUBJECT, claims)
            return GrantedToken(SecretStr(token), lifetime_seconds=3600)

        return KeptToken(grant, clock=seconds_since_boot)

    @asynccontextmanager
    async def session(self, port: int, url: str, bearer: Callable[[], SecretStr]) -> AsyncGenerator[Watched]:
        async with open_member_session(url, bearer, transport=ToLoopback(port)) as session:
            yield Watched(session, self.before, self.calls, self.windows)

    def sweep(
        self,
        *answers: object,
        read: Callable[[], Awaitable[Inbox | Stopped]] | None = None,
        clock: Callable[[], float] = seconds_since_boot,
        port: int | None = None,
        between: Callable[[float], None] = lambda _seconds: None,
    ) -> LogStream:
        """Runs one sweep over each of `answers`, what aco answers `read_inbox`, or `read` as often, and hands back the
        log."""
        queued = list(answers)

        async def answered() -> Inbox | Stopped:
            return inbox_of(queued.pop(0)) if read is None else await read()

        def opened(url: str, bearer: Callable[[], SecretStr]) -> AbstractAsyncContextManager[Watched]:
            return self.session(port or self.port, url, bearer)

        loop = keep_reporting(
            self.mcp_url,
            self.token(),
            "agent-babbage",
            read=answered,
            wait=SweepWait(len(answers), between),
            clock=clock,
            open_session=opened,
        )
        with captured("board-messenger") as lines, pytest.raises(SweptEnoughError):
            asyncio.run(loop)
        return lines

    def read_by(self, subject: str) -> dict[str, object]:
        answer = self.people[subject].get(CARDS_PATH)
        assert answer.status_code == HTTPStatus.OK
        return answer.json()

    def cards_shown(self) -> list[tuple[str, int]]:
        cards = cast("list[dict[str, object]]", self.read_by(OWNER)["cards"])
        return sorted((cast("str", each["repository"]), cast("int", each["item"])) for each in cards)

    def steps_shown(self) -> list[tuple[str, int]]:
        answer = self.people[OWNER].get(STEPS_PATH)
        assert answer.status_code == HTTPStatus.OK
        steps = cast("list[dict[str, object]]", answer.json()["steps"])
        return sorted((cast("str", each["repository"]), cast("int", each["item"])) for each in steps)

    def named_incomplete(self) -> list[tuple[str, int | None]]:
        report = cast("dict[str, object]", self.read_by(OWNER)["report"])
        entries = cast("list[dict[str, object]]", report["incomplete"])
        return sorted(
            ((cast("str", each["repository"]), cast("int | None", each["item"])) for each in entries),
            key=lambda entry: (entry[0], entry[1] or 0),
        )

    def reported_at(self) -> object:
        return cast("dict[str, object]", self.read_by(OWNER)["report"])["reported_at"]

    def asked(self) -> list[object]:
        return [arguments["item"] for name, arguments, _ in self.calls if name == ASK]

    def reports_sent(self) -> list[JsonObject]:
        return [arguments for name, arguments, _ in self.calls if name == REPORT_WAITING]


@pytest.fixture
def serving(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> Callable[[Callable[[Board], None]], None]:
    """Runs a test's body against Board served with the agent seated in a stay that admits its owner, and a person who
    signs in only where a test lets her. While the test holds `first_list_awaited`, Board's front has no sharing list
    yet and answers 503."""
    seed_account(migrated_database, NEWCOMER)
    seat_the_agent(migrated_database, admitted=(OWNER, NEWCOMER))

    def serve(body: Callable[[Board], None]) -> None:
        awaited: list[bool] = []
        agreed = ListHolder(a_list_of(OWNER, SECOND, NEWCOMER))

        def run(port: int, people: dict[str, httpx2.Client]) -> None:
            body(
                Board(migrated_database, issuer, mcp_url, port, people, sharing_list=agreed, first_list_awaited=awaited)
            )

        def list_now() -> ListNow:
            return FirstList.AWAITED if awaited else agreed.current

        serve_signed_in(build_directory, issuer, (OWNER, SECOND), run, sharing_list=list_now)

    return serve


def refused_items(lines: LogStream) -> list[tuple[object, object, object]]:
    return [(line["repository"], line["item"], line["code"]) for line in lines.events("messenger.card_not_kept")]


def test_the_waiting_lines_show_to_the_owner_alone_after_one_sweep_and_name_him_as_the_only_listener(
    serving: Callable[[Callable[[Board], None]], None],
) -> None:
    def body(board: Board) -> None:
        lines = board.sweep(THE_FIRST_INBOX)

        shown = cast("list[dict[str, object]]", board.read_by(OWNER)["cards"])
        assert board.cards_shown() == ALL_THREE
        assert shown[0]["asked_by"] == ASKED_BY
        assert shown[0]["card_hash"] == waiting_line(7)["card_hash"]
        assert shown[0]["card"] == {**card(), "text": waiting_line(7)["text"]}
        assert board.named_incomplete() == []
        assert cast("dict[str, object]", board.read_by(OWNER)["report"])["fresh"] is True
        assert board.read_by(SECOND) == {"cards": [], "report": "never"}
        assert board.database.rows(CARDS_HELD) == [(*key, [OWNER], []) for key in ALL_THREE]
        assert [(row[3], row[4]) for row in reports_held(board.database)] == [([OWNER], [])]
        [window] = board.windows
        assert window is not None
        assert len(board.calls) == 4
        assert {meta.told_present for _, _, meta in board.calls} == {window.present}
        assert [line["read"] for line in lines.events("messenger.reported")] == [2]

    serving(body)


@pytest.mark.parametrize(
    ("second", "cards", "incomplete"),
    [
        pytest.param(
            inbox_answer(repository("owner/a", 7), repository("owner/b", 3)),
            [("owner/a", 7), ("owner/b", 3)],
            [],
            id="a-line-gone-from-a-read-repository-takes-its-card",
        ),
        pytest.param(
            inbox_answer(repository("owner/a", 7, 8), {"repository": "owner/b", "unavailable": "made up"}),
            ALL_THREE,
            [("owner/b", None)],
            id="an-unavailable-repository-keeps-its-cards-and-is-named",
        ),
        pytest.param(
            inbox_answer(
                repository("owner/a", 7, 8),
                unreadable=[{"directory": "/made/up", "reason": "made up", "repository": "owner/b"}],
            ),
            ALL_THREE,
            [("owner/b", None)],
            id="an-unreadable-repository-keeps-its-cards-and-is-named",
        ),
        pytest.param(
            inbox_answer(repository("owner/a", 7, unread=[8]), repository("owner/b", 3)),
            ALL_THREE,
            [("owner/a", 8)],
            id="an-unread-item-keeps-its-card-and-is-named",
        ),
        pytest.param(
            inbox_answer(repository("owner/a", 7, 8)),
            ALL_THREE,
            [("owner/b", None)],
            id="a-repository-gone-from-the-answer-keeps-its-cards-and-board-names-it",
        ),
        pytest.param(
            inbox_answer(
                repository_read(
                    "owner/a",
                    item_row(7, waiting_line(7)),
                    item_row(8, {key: value for key, value in waiting_line(8).items() if key != "card_hash"}),
                ),
                repository("owner/b", 3),
            ),
            ALL_THREE,
            [("owner/a", 8)],
            id="a-line-without-a-hash-names-its-item",
        ),
        pytest.param(
            inbox_answer(
                repository_read(
                    "owner/a",
                    item_row(7, waiting_line(7)),
                    item_row(8, waiting_line(8)),
                    item_row(9, card_line_of_a_newer_aco()),
                ),
                repository("owner/b", 3),
            ),
            ALL_THREE,
            [("owner/a", 9)],
            id="a-card-with-a-key-board-does-not-declare-is-kept-nowhere-and-named",
        ),
        pytest.param(
            inbox_answer(
                repository_read(
                    "owner/a",
                    item_row(7, waiting_line(7)),
                    item_row(8, {**waiting_line(8), "card_hash": waiting_line(7)["card_hash"]}),
                ),
                repository("owner/b", 3),
            ),
            ALL_THREE,
            [("owner/a", 8)],
            id="a-line-whose-hash-board-does-not-confirm-is-named",
        ),
    ],
)
def test_the_next_sweep_removes_only_what_it_read_and_names_the_rest(
    serving: Callable[[Callable[[Board], None]], None],
    second: dict[str, object],
    cards: list[tuple[str, int]],
    incomplete: list[tuple[str, int | None]],
) -> None:
    def body(board: Board) -> None:
        board.sweep(THE_FIRST_INBOX)
        board.sweep(second)

        assert board.cards_shown() == cards
        assert board.named_incomplete() == incomplete

    serving(body)


@pytest.mark.parametrize(
    ("second", "steps", "incomplete"),
    [
        pytest.param(
            inbox_answer(repository("owner/a", steps=(7,)), repository("owner/b")),
            [("owner/a", 7)],
            [],
            id="a-settled-step-is-gone",
        ),
        pytest.param(
            inbox_answer(repository("owner/a", steps=(7,))),
            [("owner/a", 7), ("owner/b", 3)],
            [("owner/b", None)],
            id="a-repository-gone-from-the-answer-keeps-its-step-and-is-named",
        ),
    ],
)
def test_the_next_sweep_keeps_the_steps_that_wait_and_those_of_a_repository_it_did_not_read(
    serving: Callable[[Callable[[Board], None]], None],
    second: dict[str, object],
    steps: list[tuple[str, int]],
    incomplete: list[tuple[str, int | None]],
) -> None:
    def body(board: Board) -> None:
        board.sweep(inbox_answer(repository("owner/a", steps=(7,)), repository("owner/b", steps=(3,))))
        assert board.steps_shown() == [("owner/a", 7), ("owner/b", 3)]

        board.sweep(second)

        assert board.steps_shown() == steps
        assert board.named_incomplete() == incomplete

    serving(body)


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(inbox_answer(), id="no-repository-read"),
        pytest.param({"repositories": []}, id="another-shape"),
        pytest.param(
            inbox_answer(*[repository_read(f"owner/{number}") for number in range(MOST_ENTRIES + 1)]),
            id="one-over-the-largest-list",
        ),
    ],
)
def test_a_sweep_that_stops_sends_nothing_and_the_earlier_report_stands(
    serving: Callable[[Callable[[Board], None]], None], answer: object
) -> None:
    def body(board: Board) -> None:
        board.sweep(THE_FIRST_INBOX)
        earlier = board.reported_at()
        board.calls.clear()

        board.sweep(answer)

        assert board.calls == []
        assert (board.cards_shown(), board.reported_at()) == (ALL_THREE, earlier)

    serving(body)


def refuse_the_cards_of_item_8(board: Board) -> dict[str, object]:
    """Makes the store unable to keep the card of item 8, and answers the inbox."""
    with board.database.connect() as connection:
        connection.execute("ALTER TABLE cards ADD CONSTRAINT refused_for_a_test CHECK (item <> 8)")
    return inbox_answer(repository("owner/a", 7, 8), repository("owner/b", 3))


def a_card_too_large_for_the_front(_board: Board) -> dict[str, object]:
    huge = card_line(text="x" * 2_000_000)
    return inbox_answer(
        repository_read("owner/a", item_row(7, waiting_line(7)), item_row(8, huge)), repository("owner/b", 3)
    )


@pytest.mark.parametrize(
    ("inbox", "code"),
    [
        pytest.param(refuse_the_cards_of_item_8, "refused", id="a-card-the-store-cannot-keep"),
        pytest.param(a_card_too_large_for_the_front, "http_413", id="a-card-the-front-refuses-with-a-status"),
    ],
)
def test_an_ask_that_fails_by_itself_names_its_item_and_the_rest_is_reported(
    serving: Callable[[Callable[[Board], None]], None], inbox: Callable[[Board], dict[str, object]], code: str
) -> None:
    def body(board: Board) -> None:
        lines = board.sweep(inbox(board))

        assert board.cards_shown() == [("owner/a", 7), ("owner/b", 3)]
        assert board.named_incomplete() == [("owner/a", 8)]
        assert refused_items(lines) == [("owner/a", 8, code)]

    serving(body)


def test_a_connection_cut_inside_an_ask_ends_the_sweep_and_the_next_one_reports(
    serving: Callable[[Callable[[Board], None]], None],
) -> None:
    def body(board: Board) -> None:
        with stallable_proxy(("127.0.0.1", board.port)) as proxy:
            cut_once = [True]

            def cut(name: str, _arguments: JsonObject) -> None:
                if name == ASK and cut_once:
                    cut_once.pop()
                    proxy.cut()

            def restored(_seconds: float) -> None:
                proxy.restore()

            board.before = cut
            lines = board.sweep(THE_FIRST_INBOX, THE_FIRST_INBOX, port=proxy.port, between=restored)

        assert sweep_stops(lines) == ["network"]
        assert board.cards_shown() == ALL_THREE

    serving(body)


def brings_a_token_board_refuses(board: Board) -> None:
    board.claims = [{"aud": "https://elsewhere.test/mcp"}]


def has_no_sharing_list_yet(board: Board) -> None:
    board.first_list_awaited.append(True)


@pytest.mark.parametrize(
    ("outage", "code"),
    [
        pytest.param(brings_a_token_board_refuses, "http_401", id="a-refused-token-is-dropped"),
        pytest.param(has_no_sharing_list_yet, "http_503", id="a-board-that-is-not-ready"),
    ],
)
def test_a_sweep_that_meets_an_outage_is_logged_and_the_next_one_reports(
    serving: Callable[[Callable[[Board], None]], None], outage: Callable[[Board], None], code: str
) -> None:
    def body(board: Board) -> None:
        outage(board)

        lines = board.sweep(THE_FIRST_INBOX, THE_FIRST_INBOX, between=lambda _seconds: board.first_list_awaited.clear())

        assert sweep_stops(lines) == [code]
        assert board.cards_shown() == ALL_THREE

    serving(body)


def test_a_person_who_signs_in_between_the_window_and_the_ask_ends_the_sweep_and_the_earlier_report_stands(
    serving: Callable[[Callable[[Board], None]], None],
) -> None:
    def body(board: Board) -> None:
        board.sweep(THE_FIRST_INBOX)
        earlier = board.reported_at()
        board.calls.clear()

        with ExitStack() as stack:
            signed: list[str] = []

            def a_newcomer_signs_in(_name: str, _arguments: JsonObject) -> None:
                if not signed:
                    signed.append(NEWCOMER)
                    stack.enter_context(signed_in(board.port, board.issuer, signed[0], (LOGIN_GROUP,)))

            board.before = a_newcomer_signs_in
            lines = board.sweep(inbox_answer(repository("owner/a", 7), repository("owner/b", 3)))

        assert sweep_stops(lines) == ["audience_changed"]
        assert board.reports_sent() == []
        assert (board.cards_shown(), board.reported_at()) == (ALL_THREE, earlier)

    serving(body)


def test_a_read_older_than_the_interval_sends_no_report(serving: Callable[[Callable[[Board], None]], None]) -> None:
    def body(board: Board) -> None:
        now = [0.0]

        async def read() -> Inbox | Stopped:
            now[0] += THE_INTERVAL_SECONDS + 1
            return inbox_of(THE_FIRST_INBOX)

        lines = board.sweep(THE_FIRST_INBOX, read=read, clock=lambda: now[0])

        assert sweep_stops(lines) == ["read_too_old"]
        assert board.asked() == [7, 8, 3]
        assert board.reports_sent() == []
        assert board.read_by(OWNER)["report"] == "never"

    serving(body)


def test_an_account_that_is_not_seated_starts_no_aco(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    stand_in = aco_stand_in(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(stand_in.directory))

    def run(port: int) -> None:
        board = Board(migrated_database, issuer, mcp_url, port, {})

        lines = board.sweep(None, read=partial(read_inbox, seconds=WAIT_SECONDS))

        assert sweep_stops(lines) == ["not_seated"]

    serve_on_loopback(build_directory, issuer, run, **everyone_agrees(OWNER))
    assert stand_in.starts() == []


def the_owner_says_no(board: Board) -> None:
    """The list the app reads keeps everyone's yes but the owner's."""
    board.sharing_list.current = a_list_of(SECOND, NEWCOMER)


def test_after_a_signed_out_owners_no_the_next_sweep_starts_no_aco(
    serving: Callable[[Callable[[Board], None]], None], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stand_in = aco_stand_in(tmp_path / "bin")
    monkeypatch.setenv("PATH", str(stand_in.directory))

    def body(board: Board) -> None:
        the_owner_leaves(board.database)
        the_owner_says_no(board)

        lines = board.sweep(None, read=partial(read_inbox, seconds=WAIT_SECONDS))

        assert sweep_stops(lines) == ["not_seated"]

    serving(body)
    assert stand_in.starts() == []


def test_a_signed_out_owners_no_during_a_sweep_stops_it_as_not_held(
    serving: Callable[[Callable[[Board], None]], None],
) -> None:
    def body(board: Board) -> None:
        the_owner_leaves(board.database)
        board.before = lambda _name, _arguments: the_owner_says_no(board)

        lines = board.sweep(THE_FIRST_INBOX)

        assert sweep_stops(lines) == ["not_held"]
        assert board.asked() == [7]
        assert board.database.rows(CARDS_HELD) == []
        assert reports_held(board.database) == []

    serving(body)
