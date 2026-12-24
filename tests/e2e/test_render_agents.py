"""The Agents view in Chromium, in each language: the kit's agent control over a real agent that listens on its
standing, what a tap does, who sits at the centre and how long each remembers, how the view follows the centre by
itself and what it shows when it cannot, the sentence a person who is not known yes reads, the sentence where there is
nothing to call, and the kit's render pass. The module serves a board of its own, whose sharing list each test sets.

Every page stands on a paused clock, so only a test's own move brings a timer read. A read counts as settled when the
page shows what it brought, never when its answer arrived: the next timer is planned only then."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING
from uuid import uuid4

import logline.testing
import pytest
from agents.calling import callers_group
from agents.mcp_wire import MCP_ENDPOINT_PATH
from agents.member import ACCEPT_INVITATION_TOOL, DECLINE_INVITATION_TOOL, STANDING_URI
from design.testing import STANDARD_SIZES, assert_render_pass
from design.words import text as kit_text
from playwright.sync_api import expect

from board.web.account import ACCOUNT_PATH
from board.web.calling import CENTRE_AGENTS_PATH
from board.web.centre import CENTRE, FirstList
from board.web.decisions import CARDS_PATH
from board.web.words import SOURCE_LANGUAGE, WORDS, text
from tests.support.calling import (
    AGENT_NAME,
    SAME_ORIGIN,
    a_list_of,
    a_person_leaves,
    accept_arguments,
    decline_arguments,
)
from tests.support.issuer_in_browser import answering, become, paused_clock
from tests.support.mcp import listening_on, resource_token, standing_read_by, tool_called_by
from tests.support.people import seed_account
from tests.support.scratch_database import scratch_database
from tests.support.served_board import serving_board
from tests.support.sign_in import LOGIN_GROUP

if TYPE_CHECKING:
    from collections.abc import Generator, Iterator

    from design.testing import Size
    from design.words import Key
    from playwright.sync_api import APIResponse, Locator, Page, Request, Route

    from board.web.centre import ListNow
    from board.web.words import Language
    from tests.support.issuer_in_browser import RunningBoard, SignedInSessions
    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.e2e

# The pause between a read that settled and the next, and the deadline of a read without an answer.
READ_AGAIN_MILLISECONDS = 5_000
READ_DEADLINE_MILLISECONDS = 30_000
# Past the kit's four seconds for which an ended row shows its outcome.
PAST_THE_OUTCOME_MILLISECONDS = 4_500
# Past the frame, at most 100 ms, that SvelteKit lets the browser paint before it navigates.
FRAME_MILLISECONDS = 100
SECOND_AGENT_NAME = "Dvorak"


def move_the_clock(page: Page, milliseconds: int = READ_AGAIN_MILLISECONDS) -> None:
    page.clock.fast_forward(milliseconds)


def tick(page: Page) -> None:
    """Time passes between two events, so that no press ties with a read."""
    move_the_clock(page, 1)


def press(page: Page, button: Locator, gesture: str = "click") -> None:
    tick(page)
    getattr(button, gesture)()


def show_or_hide(page: Page, state: str) -> None:
    tick(page)
    become(page, state)


def every_request_is_collected(page: Page) -> None:
    """Returns once a request of the test's own has come back: what the page asked before it is collected by then."""
    page.evaluate("() => fetch('/health').then(answer => answer.text())")


def loaded(page: Page) -> Locator:
    """What only the view that loaded holds, and its error words do not."""
    return page.locator("section[aria-live]")


def served_now(route: Route) -> APIResponse:
    """The server's answer to the page's press, made now. A press sent on from a route lacks the header the browser adds
    beyond it, by which the server knows its own page."""
    answer = route.fetch(headers={**route.request.all_headers(), **SAME_ORIGIN})
    assert answer.ok
    return answer


class HeldRequests:
    """The requests to `url` that the page asked from now on and that wait for the test's answer."""

    def __init__(self, page: Page, url: str) -> None:
        self.routes: list[Route] = []
        self._page = page
        self._mark = f"held-{uuid4().hex}"
        page.route(url, self._hold)

    def _hold(self, route: Route) -> None:
        self.routes.append(route)
        arrived = [self._mark, len(self.routes)]
        self._page.evaluate("([mark, count]) => document.body.setAttribute(mark, count)", arrived)

    def wait_for(self, count: int = 1) -> None:
        expect(self._page.locator(f"body[{self._mark}='{count}']")).to_have_count(1)


def with_every_agent_named(answer: APIResponse, name: str) -> object:
    """The control as `answer` holds it, with each agent under `name`, which shows on the page that it arrived."""
    control = answer.json()
    for agent in (*control["rows"], *control["seated"]):
        agent["name"] = name
    return control


def answer_named(route: Route, name: str) -> None:
    route.fulfill(json=with_every_agent_named(route.fetch(), name))


class SharingListOfTheTest:
    """The sharing list the module's board reads, which a test sets."""

    def __init__(self) -> None:
        self.held: ListNow = None

    def __call__(self) -> ListNow:
        return self.held


@pytest.fixture(scope="module")
def sharing_list() -> SharingListOfTheTest:
    return SharingListOfTheTest()


@pytest.fixture(scope="module")
def board_database(worker_id: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[ScratchDatabase]:
    with scratch_database(worker_id, tmp_path_factory.mktemp("agents-database")) as database:
        yield database


@pytest.fixture(scope="module")
def board(
    board_database: ScratchDatabase, sharing_list: SharingListOfTheTest, tmp_path_factory: pytest.TempPathFactory
) -> Iterator[RunningBoard]:
    directory = tmp_path_factory.mktemp("agents-board")
    with (
        logline.testing.configured("board"),
        serving_board(board_database, directory, sharing_list=sharing_list) as running,
    ):
        yield running


@dataclass(frozen=True)
class Centre:
    """One test's centre: an owner who holds a live session, the owner's agent, and a viewer of its own."""

    board: RunningBoard
    database: ScratchDatabase
    sharing_list: SharingListOfTheTest
    sessions: SignedInSessions
    language: Language
    owner: str
    agent: str
    viewer: str
    agent_name: str = AGENT_NAME

    @property
    def mcp_url(self) -> str:
        return f"{self.board.origin}{MCP_ENDPOINT_PATH}"

    @property
    def port(self) -> int:
        return int(self.board.origin.rsplit(":", 1)[1])

    def everyone_agrees(self, *people: str) -> None:
        self.sharing_list.held = a_list_of(*people, issuer=self.board.issuer_url)

    def agent_token(self) -> str:
        claims = {"iss": self.board.issuer_url, "agent_owner": self.owner, "agent_name": self.agent_name}
        return resource_token(self.board.issuer, self.mcp_url, self.agent, claims)

    @contextmanager
    def the_agent_listening(self) -> Generator[None]:
        with listening_on(self.port, self.agent_token(), STANDING_URI, origin=self.board.origin):
            yield

    def answer_the_call(self, tool: str, keep_days: int | None = None) -> None:
        """The agent's accept, which names `keep_days`, or decline of the invitation its standing carries, on a thread
        of its own, since the browser's thread runs an event loop."""
        with ThreadPoolExecutor(max_workers=1) as agent:
            agent.submit(self._answer_the_call, tool, keep_days).result()

    def _answer_the_call(self, tool: str, keep_days: int | None) -> None:
        token = self.agent_token()
        [standing] = standing_read_by(self.port, self.mcp_url, token).standings
        assert standing.invitation is not None
        invitation, epoch = standing.invitation.id, standing.invitation.epoch
        arguments = (
            accept_arguments(invitation=invitation, epoch=epoch, place=CENTRE, keep_days=keep_days)
            if tool == ACCEPT_INVITATION_TOOL
            else decline_arguments(invitation=invitation, epoch=epoch, place=CENTRE)
        )
        tool_called_by(self.port, self.mcp_url, token, tool, arguments, None)

    @contextmanager
    def opened_by_the_viewer(self, groups: tuple[str, ...] | None = None) -> Generator[Page]:
        """The Agents view of the viewer, a member of the owner's callers group unless `groups` says otherwise."""
        member = (LOGIN_GROUP, callers_group(self.owner))
        with self.sessions.context(self.viewer, self.language, member if groups is None else groups) as context:
            page = context.new_page()
            paused_clock(page)
            page.goto(f"{self.board.origin}/agents")
            expect(loaded(page)).to_be_attached()
            yield page
            page.unroute_all(behavior="ignoreErrors")

    def word(self, key: Key) -> str:
        return kit_text(self.language, key)

    def call_button(self, page: Page) -> Locator:
        return page.get_by_role("button", name=kit_text(self.language, "agent.callLabel", name=self.agent_name))

    def send_away_button(self, page: Page) -> Locator:
        return page.get_by_role("button", name=kit_text(self.language, "agent.askToLeaveLabel", name=self.agent_name))

    def seated_heading(self, page: Page) -> Locator:
        return page.get_by_role("heading", level=2, name=text(self.language, "agents.seated"))


@pytest.fixture
def centre(
    board: RunningBoard,
    board_database: ScratchDatabase,
    sharing_list: SharingListOfTheTest,
    sessions: SignedInSessions,
    language: Language,
) -> Iterator[Centre]:
    owner, agent, viewer = (f"{kind}-{uuid4().hex}" for kind in ("owner", "agent", "viewer"))
    seed_account(board_database, owner, sessions=1)
    sharing_list.held = None
    yield Centre(board, board_database, sharing_list, sessions, language, owner, agent, viewer)
    # Whoever stays present, or seated, would be judged by the next test's sharing list.
    with board_database.connect() as connection:
        connection.execute("DELETE FROM sessions")
        connection.execute("DELETE FROM centre_seats")


def reads_of_the_control(page: Page) -> list[str]:
    """Collects, from now on, the reads of the control that the page asks."""
    asked: list[str] = []

    def keep(request: Request) -> None:
        if request.method == "GET" and request.url.endswith(CENTRE_AGENTS_PATH):
            asked.append(request.url)

    page.on("request", keep)
    return asked


def test_a_tap_calls_the_agent_and_shows_its_own_answer_without_a_second_read(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        reads = reads_of_the_control(page)

        press(page, centre.call_button(page))

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.calling"))
        expect(centre.call_button(page)).to_have_count(0)
        every_request_is_collected(page)
        assert reads == []


@pytest.mark.parametrize(
    ("yes", "leaves", "refusal", "rows"),
    [
        pytest.param((), False, "agent.tryAgain", 1, id="without-a-sharing-list-it-asks-to-try-again"),
        pytest.param(("viewer",), False, "agent.notEveryoneAgreed", 1, id="when-somebody-present-did-not-agree"),
        pytest.param(("viewer", "owner"), True, "agent.ownerAbsent", 0, id="when-the-owner-left-meanwhile"),
    ],
)
def test_a_refused_tap_shows_the_reason_and_reads_again(
    centre: Centre, yes: tuple[str, ...], leaves: bool, refusal: Key, rows: int
) -> None:
    if yes:
        centre.everyone_agrees(*(centre.viewer if each == "viewer" else centre.owner for each in yes))
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        if leaves:
            a_person_leaves(centre.database, centre.owner)

        with page.expect_response(lambda answer: answer.url.endswith(CENTRE_AGENTS_PATH)):
            press(page, centre.call_button(page))

        expect(page.get_by_role("alert")).to_have_text(centre.word(refusal))
        expect(centre.call_button(page)).to_have_count(rows)


def test_a_tap_without_an_answer_asks_to_try_again_reads_again_and_the_next_visible_read_forgets_it(
    centre: Centre,
) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        page.route("**/call", answering(500))
        # The name shows that the press's own read has settled.
        page.route(f"**{CENTRE_AGENTS_PATH}", lambda route: answer_named(route, "Elgar"))

        press(page, centre.call_button(page))

        expect(replace(centre, agent_name="Elgar").call_button(page)).to_have_count(1)
        expect(page.get_by_role("alert")).to_have_text(centre.word("agent.tryAgain"))

        show_or_hide(page, "visible")

        expect(page.get_by_role("alert")).to_have_count(0)


def test_the_next_tap_after_a_refused_one_shows_its_own_answer_without_the_refusal(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        page.route("**/call", answering(500))
        with page.expect_response(lambda answer: answer.url.endswith(CENTRE_AGENTS_PATH)):
            press(page, centre.call_button(page))
        expect(page.get_by_role("alert")).to_have_text(centre.word("agent.tryAgain"))
        page.unroute("**/call")

        press(page, centre.call_button(page))

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.calling"))
        expect(page.get_by_role("alert")).to_have_count(0)


@contextmanager
def an_agent_called_in(centre: Centre, *also_yes: str, keep_days: int | None = None) -> Generator[None]:
    """The agent listens and sits for `keep_days` days, called in by a member of its own, who said yes as the owner and
    `also_yes` did."""
    caller = replace(centre, viewer=f"caller-{uuid4().hex}")
    centre.everyone_agrees(caller.viewer, centre.owner, *also_yes)
    with centre.the_agent_listening(), caller.opened_by_the_viewer() as page:
        press(page, caller.call_button(page))
        expect(page.get_by_role("status")).to_be_visible()
        centre.answer_the_call(ACCEPT_INVITATION_TOOL, keep_days)
        yield


@pytest.mark.parametrize(
    "keep_days", [pytest.param(30, id="with-its-keep-period"), pytest.param(None, id="without-a-keep-period")]
)
def test_a_seated_agent_shows_to_a_person_who_may_not_send_it_away(centre: Centre, keep_days: int | None) -> None:
    period = () if keep_days is None else (kit_text(centre.language, "aiMark.keeps", count=keep_days),)
    line = " ".join((centre.word("aiMark.label"), AGENT_NAME, *period))
    with (
        an_agent_called_in(centre, centre.viewer, keep_days=keep_days),
        centre.opened_by_the_viewer((LOGIN_GROUP,)) as page,
    ):
        expect(centre.seated_heading(page)).to_be_visible()
        expect(page.get_by_role("main").get_by_role("listitem")).to_have_text([line])
        expect(centre.send_away_button(page)).to_have_count(0)


def test_a_read_that_started_before_a_press_does_not_replace_the_presss_answer(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        held = HeldRequests(page, f"**{CENTRE_AGENTS_PATH}")
        show_or_hide(page, "visible")
        held.wait_for()
        [route] = held.routes
        # The answer is the server's before the press, and reaches the page only after it.
        answer = route.fetch()
        press(page, centre.call_button(page))
        expect(page.get_by_role("status")).to_have_text(centre.word("agent.calling"))

        with page.expect_request_finished(lambda request: request.url.endswith(CENTRE_AGENTS_PATH)):
            route.fulfill(response=answer)
        every_request_is_collected(page)

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.calling"))
        expect(centre.call_button(page)).to_have_count(0)


def test_a_presss_answer_that_a_newer_read_passed_does_not_replace_it_and_the_view_reads_once_more(
    centre: Centre,
) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        held = HeldRequests(page, "**/call")
        press(page, centre.call_button(page))
        held.wait_for()
        [route] = held.routes
        # The server has acted on the press; its answer reaches the page only after the agent's decline was shown.
        answer = served_now(route)
        centre.answer_the_call(DECLINE_INVITATION_TOOL)
        show_or_hide(page, "visible")
        expect(page.get_by_role("status")).to_have_text(centre.word("agent.busy"))
        reads = reads_of_the_control(page)

        tick(page)
        with page.expect_request_finished(lambda request: request.url.endswith(CENTRE_AGENTS_PATH)):
            route.fulfill(response=answer)
        every_request_is_collected(page)

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.busy"))
        assert len(reads) == 1


@pytest.mark.parametrize(
    "served_first",
    [pytest.param(True, id="served-first-answered-last"), pytest.param(False, id="served-last")],
)
def test_a_presss_answer_that_a_later_presss_answer_passed_is_dropped_and_the_view_reads_once_more(
    centre: Centre, served_first: bool
) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    second = replace(centre, agent=f"agent-{uuid4().hex}", agent_name=SECOND_AGENT_NAME)
    with centre.the_agent_listening(), second.the_agent_listening(), centre.opened_by_the_viewer() as page:
        calling = page.get_by_role("status")
        held = HeldRequests(page, "**/call")
        press(page, centre.call_button(page))
        held.wait_for()
        [route] = held.routes
        answer = served_now(route) if served_first else None
        # The second press goes through: the later route wins.
        page.route("**/call", lambda each: each.continue_())
        press(page, second.call_button(page))
        expect(calling).to_have_count(2 if served_first else 1)
        reads = reads_of_the_control(page)

        tick(page)
        with page.expect_request_finished(lambda request: request.url.endswith(CENTRE_AGENTS_PATH)):
            if answer is None:
                route.continue_()
            else:
                route.fulfill(response=answer)
        every_request_is_collected(page)

        expect(calling).to_have_count(2)
        assert len(reads) == 1


def test_the_refusal_line_stands_through_the_presss_own_read_and_goes_with_the_next_timer_read(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        main = page.get_by_role("main")
        pressed = HeldRequests(page, "**/call")
        press(page, centre.call_button(page))
        pressed.wait_for()
        # A read that started after the press is shown before the press is refused.
        reads = HeldRequests(page, f"**{CENTRE_AGENTS_PATH}")
        show_or_hide(page, "visible")
        reads.wait_for(1)
        answer_named(reads.routes[0], "Elgar")
        expect(main).to_contain_text("Elgar")

        tick(page)
        pressed.routes[0].fulfill(status=500)
        reads.wait_for(2)
        expect(page.get_by_role("alert")).to_have_text(centre.word("agent.tryAgain"))
        answer_named(reads.routes[1], "Franck")
        expect(main).to_contain_text("Franck")
        expect(page.get_by_role("alert")).to_have_text(centre.word("agent.tryAgain"))
        page.unroute(f"**{CENTRE_AGENTS_PATH}")

        move_the_clock(page)

        expect(page.get_by_role("alert")).to_have_count(0)


@pytest.mark.parametrize("gesture", [pytest.param("click", id="tap"), pytest.param("dblclick", id="double-tap")])
def test_an_agent_that_came_is_sent_away_by_one_press(centre: Centre, gesture: str) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        press(page, centre.call_button(page))
        expect(page.get_by_role("status")).to_be_visible()
        expect(centre.seated_heading(page)).to_have_count(0)
        centre.answer_the_call(ACCEPT_INVITATION_TOOL)
        move_the_clock(page)
        expect(centre.send_away_button(page)).to_be_visible()
        expect(centre.seated_heading(page)).to_be_visible()
        presses: list[str] = []
        page.on("request", lambda request: presses.append(request.url) if request.method == "POST" else None)

        press(page, centre.send_away_button(page), gesture)

        expect(centre.call_button(page)).to_be_visible()
        expect(centre.send_away_button(page)).to_have_count(0)
        expect(centre.seated_heading(page)).to_have_count(0)
        assert len(presses) == 1


def test_a_declined_call_shows_its_outcome_and_then_the_call_key(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        press(page, centre.call_button(page))
        expect(page.get_by_role("status")).to_be_visible()
        centre.answer_the_call(DECLINE_INVITATION_TOOL)

        move_the_clock(page)

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.busy"))
        move_the_clock(page, PAST_THE_OUTCOME_MILLISECONDS)
        expect(centre.call_button(page)).to_be_visible()


def test_a_call_the_owner_left_shows_its_outcome_and_then_no_row(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        press(page, centre.call_button(page))
        expect(page.get_by_role("status")).to_be_visible()
        a_person_leaves(centre.database, centre.owner)

        move_the_clock(page)

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.ownerAbsent"))
        move_the_clock(page, PAST_THE_OUTCOME_MILLISECONDS)
        expect(page.get_by_text(centre.word("agent.empty"))).to_be_visible()


@pytest.mark.parametrize(
    ("member", "owns_the_agent"),
    [
        pytest.param(True, False, id="a-member-of-a-callers-group-reads-the-kits-empty-sentence"),
        pytest.param(False, False, id="a-person-outside-every-callers-group-reads-that-there-is-none-to-call"),
        pytest.param(False, True, id="an-owner-in-no-callers-group-whose-agent-is-away-reads-the-same"),
    ],
)
def test_without_a_listening_agent_only_who_may_call_sees_the_control(
    centre: Centre, member: bool, owns_the_agent: bool
) -> None:
    viewing = replace(centre, viewer=centre.owner) if owns_the_agent else centre
    groups = None if member else (LOGIN_GROUP,)
    with viewing.opened_by_the_viewer(groups) as page:
        expect(page.get_by_role("heading", level=1)).to_have_text(text(centre.language, "agents.title"))
        expect(page.get_by_text(centre.word("agent.empty"))).to_have_count(1 if member else 0)
        expect(page.get_by_text(text(centre.language, "agents.none"))).to_have_count(0 if member else 1)


def expect_the_seat_sentence_in_place_of_the_control(centre: Centre, page: Page) -> None:
    main = page.get_by_role("main")
    expect(main).to_contain_text(centre.word("seatRefusal.notKnownYes"))
    expect(main.get_by_role("link")).to_have_attribute("href", f"{centre.board.issuer_url}/account")
    expect(centre.call_button(page)).to_have_count(0)
    expect(centre.send_away_button(page)).to_have_count(0)


def test_a_person_not_known_yes_opens_the_view_on_the_kits_sentence_with_the_link_to_the_account_page(
    centre: Centre,
) -> None:
    # Another member calls the agent in, so it sits before the viewer, whom the list does not name, comes.
    with an_agent_called_in(centre, keep_days=30), centre.opened_by_the_viewer() as page:
        expect_the_seat_sentence_in_place_of_the_control(centre, page)
        expect(centre.seated_heading(page)).to_have_count(0)
        expect(page.get_by_role("main")).not_to_contain_text(AGENT_NAME)


def test_a_tap_refused_for_a_person_not_known_yes_puts_the_kits_sentence_in_place_of_the_control(
    centre: Centre,
) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        page.route("**/call", answering(409, "not-known-yes"))

        press(page, centre.call_button(page))

        expect_the_seat_sentence_in_place_of_the_control(centre, page)


def test_a_send_away_before_the_first_list_takes_the_agent_off_the_view_without_a_failure(centre: Centre) -> None:
    with an_agent_called_in(centre, centre.viewer), centre.opened_by_the_viewer() as page:
        expect(centre.send_away_button(page)).to_be_visible()
        # Board restarted and no list has come yet.
        centre.sharing_list.held = FirstList.AWAITED

        press(page, centre.send_away_button(page))

        expect(page.get_by_text(centre.word("agent.empty"))).to_be_visible()
        expect(page.get_by_role("alert")).to_have_count(0)
        expect(centre.seated_heading(page)).to_have_count(0)

        show_or_hide(page, "visible")

        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "agents.unread"))


def test_a_call_before_the_first_list_shows_the_views_error_words(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        expect(centre.call_button(page)).to_be_visible()
        centre.sharing_list.held = FirstList.AWAITED

        press(page, centre.call_button(page))

        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "agents.unread"))


def test_the_view_reads_again_five_seconds_after_its_last_read_settled(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        reads = reads_of_the_control(page)
        held = HeldRequests(page, f"**{CENTRE_AGENTS_PATH}")
        move_the_clock(page)
        held.wait_for()

        move_the_clock(page, 2 * READ_AGAIN_MILLISECONDS)
        every_request_is_collected(page)
        assert len(reads) == 1

        answer_named(held.routes[0], "Elgar")
        expect(page.get_by_role("main")).to_contain_text("Elgar")
        move_the_clock(page, READ_AGAIN_MILLISECONDS - 1)
        every_request_is_collected(page)
        assert len(reads) == 1

        tick(page)
        held.wait_for(2)
        assert len(reads) == 2


def test_a_hidden_view_never_reads_and_reads_at_once_when_it_is_shown_again(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        reads = reads_of_the_control(page)
        show_or_hide(page, "hidden")
        move_the_clock(page, 12 * READ_AGAIN_MILLISECONDS)
        page.route("**/call", answering(500))
        press(page, centre.call_button(page))
        expect(page.get_by_role("alert")).to_have_text(centre.word("agent.tryAgain"))
        every_request_is_collected(page)
        assert reads == []

        show_or_hide(page, "visible")

        expect(page.get_by_role("alert")).to_have_count(0)
        assert len(reads) == 1
        with page.expect_request_finished(lambda request: request.url.endswith(CENTRE_AGENTS_PATH)):
            move_the_clock(page)
        assert len(reads) == 2


@pytest.mark.parametrize(
    "older_first", [pytest.param(False, id="the-newer-answered-first"), pytest.param(True, id="the-older-first")]
)
def test_a_view_shown_again_during_a_read_shows_the_newest_which_alone_plans_the_next(
    centre: Centre, older_first: bool
) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        main = page.get_by_role("main")
        reads = reads_of_the_control(page)
        held = HeldRequests(page, f"**{CENTRE_AGENTS_PATH}")
        move_the_clock(page)
        held.wait_for(1)
        show_or_hide(page, "visible")
        held.wait_for(2)
        older, newer = held.routes

        def answer(route: Route, name: str) -> None:
            tick(page)
            with page.expect_request_finished(lambda request: request.url.endswith(CENTRE_AGENTS_PATH)):
                answer_named(route, name)
            every_request_is_collected(page)

        if older_first:
            answer(older, "Elgar")
            move_the_clock(page, 2 * READ_AGAIN_MILLISECONDS)
            every_request_is_collected(page)
            assert len(reads) == 2
            answer(newer, "Franck")
        else:
            answer(newer, "Franck")
            answer(older, "Elgar")
        expect(main).to_contain_text("Franck")

        move_the_clock(page)
        held.wait_for(3)
        every_request_is_collected(page)
        assert len(reads) == 3


def account_reads_of(page: Page) -> list[str]:
    """Collects, from now on, the reads of the account that the page asks."""
    asked: list[str] = []
    page.on("request", lambda request: asked.append(request.url) if request.url.endswith(ACCOUNT_PATH) else None)
    return asked


def agents_entry(centre: Centre, page: Page) -> Locator:
    views = page.get_by_role("navigation", name=text(centre.language, "nav.views"))
    return views.get_by_role("link", name=text(centre.language, "agents.title"))


def test_a_click_on_the_shown_views_entry_reads_that_view_alone_and_at_once(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        reads, account_reads = reads_of_the_control(page), account_reads_of(page)
        page.route(f"**{CENTRE_AGENTS_PATH}", lambda route: answer_named(route, "Elgar"))

        agents_entry(centre, page).click()

        expect(page.get_by_role("main")).to_contain_text("Elgar")
        move_the_clock(page, READ_AGAIN_MILLISECONDS - 1)
        every_request_is_collected(page)
        assert (len(reads), account_reads) == (1, [])
        with page.expect_request_finished(lambda request: request.url.endswith(CENTRE_AGENTS_PATH)):
            tick(page)
        assert len(reads) == 2


def test_a_view_that_fails_at_the_click_on_its_entry_keeps_the_rail_and_comes_back_by_itself(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        account_reads = account_reads_of(page)
        page.route("**/api/**", answering(500))

        agents_entry(centre, page).click()

        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "agents.unread"))
        expect(agents_entry(centre, page)).to_be_visible()
        page.unroute("**/api/**")
        move_the_clock(page)
        expect(loaded(page)).to_be_attached()
        assert account_reads == []


def test_a_click_on_the_views_entry_brings_the_view_back_over_its_error_words(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        account_reads = account_reads_of(page)
        page.route("**/api/**", answering(500))
        move_the_clock(page)
        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "agents.unread"))
        # Only the view's read answers again; the account's still fails.
        page.route(f"**{CENTRE_AGENTS_PATH}", lambda route: route.continue_())
        tick(page)

        agents_entry(centre, page).click()

        expect(loaded(page)).to_be_attached()
        expect(agents_entry(centre, page)).to_be_visible()
        assert account_reads == []


@pytest.mark.parametrize(
    "outage", [pytest.param(False, id="a-healthy-server"), pytest.param(True, id="every-read-failing")]
)
def test_a_click_on_the_shown_views_entry_while_a_switch_loads_drops_the_switch(centre: Centre, outage: bool) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        account_reads = account_reads_of(page)
        held = HeldRequests(page, f"**{CARDS_PATH}")
        views = page.get_by_role("navigation", name=text(centre.language, "nav.views"))
        views.get_by_role("link", name=text(centre.language, "decisions.title")).click()
        # SvelteKit starts a navigation a frame after its click.
        move_the_clock(page, FRAME_MILLISECONDS)
        held.wait_for()
        if outage:
            page.route("**/api/**", answering(500))

        agents_entry(centre, page).click()
        move_the_clock(page, FRAME_MILLISECONDS)
        every_request_is_collected(page)
        with page.expect_request_finished(lambda request: request.url.endswith(CARDS_PATH)):
            held.routes[0].continue_()
        move_the_clock(page, FRAME_MILLISECONDS)
        every_request_is_collected(page)

        if outage:
            expect(page.get_by_role("alert")).to_have_text(text(centre.language, "agents.unread"))
            expect(agents_entry(centre, page)).to_be_visible()
            page.unroute("**/api/**")
            move_the_clock(page)
        expect(loaded(page)).to_be_attached()
        expect(page.get_by_role("heading", level=1)).to_have_text(text(centre.language, "agents.title"))
        assert page.url == f"{centre.board.origin}/agents"
        assert account_reads == []


@pytest.mark.parametrize("answered", [pytest.param(True, id="a-failed-read"), pytest.param(False, id="no-answer")])
def test_a_read_that_brings_no_view_shows_that_board_tries_again_and_it_does(centre: Centre, answered: bool) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        address = f"**{CENTRE_AGENTS_PATH}"
        if answered:
            page.route(address, answering(500))
            move_the_clock(page)
        else:
            held = HeldRequests(page, address)
            move_the_clock(page)
            held.wait_for()
            move_the_clock(page, READ_DEADLINE_MILLISECONDS)

        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "agents.unread"))
        page.unroute(address)
        move_the_clock(page)

        expect(loaded(page)).to_be_attached()
        expect(page.get_by_role("alert")).to_have_count(0)


def test_an_ended_session_stops_the_reads_and_coming_back_to_the_page_leaves_for_sign_in(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        sign_ins: list[str] = []
        page.route("**/auth/start?**", answering(200))
        page.on("request", lambda request: sign_ins.append(request.url) if "/auth/start" in request.url else None)
        a_person_leaves(centre.database, centre.viewer)

        move_the_clock(page)

        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "error.read"))
        reads = reads_of_the_control(page)
        move_the_clock(page, 12 * READ_AGAIN_MILLISECONDS)
        show_or_hide(page, "hidden")
        every_request_is_collected(page)
        assert (reads, sign_ins) == ([], [])

        with page.expect_request("**/auth/start?**"):
            show_or_hide(page, "visible")
        assert sign_ins == [f"{centre.board.origin}/auth/start?next=%2Fagents"]


@pytest.mark.parametrize("size", STANDARD_SIZES, ids=lambda size: f"{size['width']}x{size['height']}")
def test_the_views_error_words_pass_the_kits_render_pass(centre: Centre, size: Size) -> None:
    with centre.opened_by_the_viewer() as page:
        page.set_viewport_size(size)
        page.route(f"**{CENTRE_AGENTS_PATH}", answering(500))
        move_the_clock(page)
        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "agents.unread"))

        assert_render_pass(page, language=centre.language, keys=WORDS[SOURCE_LANGUAGE], words=WORDS)


@pytest.mark.parametrize("seated", [pytest.param(False, id="to-call"), pytest.param(True, id="seated")])
@pytest.mark.parametrize("size", STANDARD_SIZES, ids=lambda size: f"{size['width']}x{size['height']}")
def test_the_view_with_an_agent_passes_the_kits_render_pass(centre: Centre, size: Size, seated: bool) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    arranged = an_agent_called_in(centre, centre.viewer, keep_days=30) if seated else centre.the_agent_listening()
    with arranged, centre.opened_by_the_viewer() as page:
        page.set_viewport_size(size)
        expect(centre.send_away_button(page) if seated else centre.call_button(page)).to_be_visible()

        assert_render_pass(page, language=centre.language, keys=WORDS[SOURCE_LANGUAGE], words=WORDS)
