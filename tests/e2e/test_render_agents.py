"""The Agents view in Chromium, in each language: the kit's agent control over a real agent that listens on its
standing, what a tap does, who sits at the centre and how long each remembers, the sentence a person who is not known
yes reads, what a view open from before a restart shows while the sharing list is awaited, and the kit's render pass.
The module serves a board of its own, whose sharing list each test sets."""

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

from board.web.calling import CENTRE_AGENTS_PATH
from board.web.centre import CENTRE, FirstList
from board.web.words import SOURCE_LANGUAGE, WORDS, text
from tests.support.calling import (
    AGENT_NAME,
    a_list_of,
    a_person_leaves,
    accept_arguments,
    decline_arguments,
)
from tests.support.issuer_in_browser import answering, become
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

# An ended row shows its outcome for the kit's four seconds before the row changes.
OUTCOME_DEADLINE_MILLISECONDS = 15_000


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

    @property
    def mcp_url(self) -> str:
        return f"{self.board.origin}{MCP_ENDPOINT_PATH}"

    @property
    def port(self) -> int:
        return int(self.board.origin.rsplit(":", 1)[1])

    def everyone_agrees(self, *people: str) -> None:
        self.sharing_list.held = a_list_of(*people, issuer=self.board.issuer_url)

    def agent_token(self) -> str:
        claims = {"iss": self.board.issuer_url, "agent_owner": self.owner, "agent_name": AGENT_NAME}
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
            page.goto(f"{self.board.origin}/agents")
            expect(page.get_by_text(text(self.language, "agents.gap"))).to_be_visible()
            yield page

    def word(self, key: Key) -> str:
        return kit_text(self.language, key)

    def call_button(self, page: Page) -> Locator:
        return page.get_by_role("button", name=kit_text(self.language, "agent.callLabel", name=AGENT_NAME))

    def send_away_button(self, page: Page) -> Locator:
        return page.get_by_role("button", name=kit_text(self.language, "agent.askToLeaveLabel", name=AGENT_NAME))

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

        centre.call_button(page).click()

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.calling"))
        expect(centre.call_button(page)).to_have_count(0)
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
            centre.call_button(page).click()

        expect(page.get_by_role("alert")).to_have_text(centre.word(refusal))
        expect(centre.call_button(page)).to_have_count(rows)


def test_a_tap_without_an_answer_asks_to_try_again_reads_again_and_the_next_visible_read_forgets_it(
    centre: Centre,
) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        page.route("**/call", answering(500))

        with page.expect_response(lambda answer: answer.url.endswith(CENTRE_AGENTS_PATH)):
            centre.call_button(page).click()

        expect(page.get_by_role("alert")).to_have_text(centre.word("agent.tryAgain"))
        expect(centre.call_button(page)).to_have_count(1)

        become(page, "visible")

        expect(page.get_by_role("alert")).to_have_count(0)


def test_the_next_tap_after_a_refused_one_shows_its_own_answer_without_the_refusal(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        page.route("**/call", answering(500))
        with page.expect_response(lambda answer: answer.url.endswith(CENTRE_AGENTS_PATH)):
            centre.call_button(page).click()
        expect(page.get_by_role("alert")).to_have_text(centre.word("agent.tryAgain"))
        page.unroute("**/call")

        centre.call_button(page).click()

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.calling"))
        expect(page.get_by_role("alert")).to_have_count(0)


@contextmanager
def an_agent_called_in(centre: Centre, *also_yes: str, keep_days: int | None = None) -> Generator[None]:
    """The agent listens and sits for `keep_days` days, called in by a member of its own, who said yes as the owner and
    `also_yes` did."""
    caller = replace(centre, viewer=f"caller-{uuid4().hex}")
    centre.everyone_agrees(caller.viewer, centre.owner, *also_yes)
    with centre.the_agent_listening(), caller.opened_by_the_viewer() as page:
        caller.call_button(page).click()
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
        held: list[tuple[Route, APIResponse]] = []

        def hold(route: Route) -> None:
            # The answer is the server's before the press, and reaches the page only after it.
            held.append((route, route.fetch()))
            page.evaluate("document.body.dataset.readHeld = ''")

        page.route(f"**{CENTRE_AGENTS_PATH}", hold)
        become(page, "visible")
        expect(page.locator("body[data-read-held]")).to_have_count(1)
        centre.call_button(page).click()
        expect(page.get_by_role("status")).to_have_text(centre.word("agent.calling"))
        [(route, answer)] = held

        with page.expect_request_finished(lambda request: request.url.endswith(CENTRE_AGENTS_PATH)):
            route.fulfill(response=answer)
        page.evaluate("() => new Promise(requestAnimationFrame)")

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.calling"))
        expect(centre.call_button(page)).to_have_count(0)


@pytest.mark.parametrize("gesture", [pytest.param("click", id="tap"), pytest.param("dblclick", id="double-tap")])
def test_an_agent_that_came_is_sent_away_by_one_press(centre: Centre, gesture: str) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        centre.call_button(page).click()
        expect(page.get_by_role("status")).to_be_visible()
        expect(centre.seated_heading(page)).to_have_count(0)
        centre.answer_the_call(ACCEPT_INVITATION_TOOL)
        become(page, "visible")
        expect(centre.send_away_button(page)).to_be_visible()
        expect(centre.seated_heading(page)).to_be_visible()
        presses: list[str] = []
        page.on("request", lambda request: presses.append(request.url) if request.method == "POST" else None)

        getattr(centre.send_away_button(page), gesture)()

        expect(centre.call_button(page)).to_be_visible()
        expect(centre.send_away_button(page)).to_have_count(0)
        expect(centre.seated_heading(page)).to_have_count(0)
        assert len(presses) == 1


def test_a_declined_call_shows_its_outcome_and_then_the_call_key(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        centre.call_button(page).click()
        expect(page.get_by_role("status")).to_be_visible()
        centre.answer_the_call(DECLINE_INVITATION_TOOL)

        become(page, "visible")

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.busy"))
        expect(centre.call_button(page)).to_be_visible(timeout=OUTCOME_DEADLINE_MILLISECONDS)


def test_a_call_the_owner_left_shows_its_outcome_and_then_no_row(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        centre.call_button(page).click()
        expect(page.get_by_role("status")).to_be_visible()
        a_person_leaves(centre.database, centre.owner)

        become(page, "visible")

        expect(page.get_by_role("status")).to_have_text(centre.word("agent.ownerAbsent"))
        expect(page.get_by_text(centre.word("agent.empty"))).to_be_visible(timeout=OUTCOME_DEADLINE_MILLISECONDS)


@pytest.mark.parametrize(
    "member",
    [
        pytest.param(True, id="a-member-of-a-callers-group-reads-the-empty-sentence"),
        pytest.param(False, id="a-person-outside-the-callers-group-reads-no-empty-sentence"),
    ],
)
def test_without_a_listening_agent_only_who_may_call_sees_the_control(centre: Centre, member: bool) -> None:
    groups = None if member else (LOGIN_GROUP,)
    with centre.opened_by_the_viewer(groups) as page:
        expect(page.get_by_role("heading", level=1)).to_have_text(text(centre.language, "agents.title"))
        expect(page.get_by_text(centre.word("agent.empty"))).to_have_count(1 if member else 0)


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

        centre.call_button(page).click()

        expect_the_seat_sentence_in_place_of_the_control(centre, page)


def test_a_send_away_before_the_first_list_takes_the_agent_off_the_view_without_a_failure(centre: Centre) -> None:
    with an_agent_called_in(centre, centre.viewer), centre.opened_by_the_viewer() as page:
        expect(centre.send_away_button(page)).to_be_visible()
        # Board restarted and no list has come yet.
        centre.sharing_list.held = FirstList.AWAITED

        centre.send_away_button(page).click()

        expect(page.get_by_text(centre.word("agent.empty"))).to_be_visible()
        expect(page.get_by_role("alert")).to_have_count(0)
        expect(centre.seated_heading(page)).to_have_count(0)

        become(page, "visible")

        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "error.read"))


def test_a_call_before_the_first_list_shows_the_views_error_words(centre: Centre) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    with centre.the_agent_listening(), centre.opened_by_the_viewer() as page:
        expect(centre.call_button(page)).to_be_visible()
        centre.sharing_list.held = FirstList.AWAITED

        centre.call_button(page).click()

        expect(page.get_by_role("alert")).to_have_text(text(centre.language, "error.read"))


@pytest.mark.parametrize("seated", [pytest.param(False, id="to-call"), pytest.param(True, id="seated")])
@pytest.mark.parametrize("size", STANDARD_SIZES, ids=lambda size: f"{size['width']}x{size['height']}")
def test_the_view_with_an_agent_passes_the_kits_render_pass(centre: Centre, size: Size, seated: bool) -> None:
    centre.everyone_agrees(centre.viewer, centre.owner)
    arranged = an_agent_called_in(centre, centre.viewer, keep_days=30) if seated else centre.the_agent_listening()
    with arranged, centre.opened_by_the_viewer() as page:
        page.set_viewport_size(size)
        expect(centre.send_away_button(page) if seated else centre.call_button(page)).to_be_visible()

        assert_render_pass(page, language=centre.language, keys=WORDS[SOURCE_LANGUAGE], words=WORDS)
