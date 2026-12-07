"""The tools that answer an invitation, over the composed app on a book in memory: an agent finds them beside ask, an
answer that finds no invitation to judge, or that agents refuses before it ends a call, answers its refusal and writes
nothing, and a book that fails during an answer ends it as the front's tool error."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from agents.calling import BookEntry, OpenInvitation
from agents.member import (
    ACCEPT_INVITATION_TOOL,
    DECLINE_INVITATION_TOOL,
    AcceptInvitationArguments,
    AcceptInvitationRefusal,
    AcceptInvitationRefused,
    DeclineInvitationArguments,
    DeclineInvitationReason,
    DeclineInvitationRefusal,
    DeclineInvitationRefused,
    PlaceRef,
)
from agents.tools import ToolOutcome
from agents.turn import TOOL_FAILED_TEXT

from board.web.centre import CENTRE
from tests.support.calling import OWNER, VIEWER, LeaseFactsLosingPlaceStore, a_list_of
from tests.support.loopback import bound_loopback_socket, serving_on_loopback
from tests.support.mcp import AGENT_SUBJECT, resource_token, tool_called_by, tools_declared_to
from tests.support.sign_in import (
    LOGIN_GROUP,
    MCP_CLIENT_ID,
    MCP_GROUP,
    InMemoryBook,
    a_book_that_fails_to_lock,
    composed_app,
    member_claims,
    sign_in,
    these_accounts_are_live,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from contextlib import AbstractContextManager
    from pathlib import Path

    from agents.mcp_server import AgentPlaceStore
    from agents.sharing import SharingList
    from agents.tools import ToolDeclaration
    from agents.turn import JsonObject
    from webauth_testing import FakeIssuer

    from board.web.centre import CentreBook

pytestmark = pytest.mark.usefixtures("sign_in_settings")

INVITATION_ID = "standing-invitation"
EPOCH = 2
PERSON = "person-subject"
OTHER_PLACE = PlaceRef(kind=CENTRE.kind, id="elsewhere")
A_PERSONS_TOKEN = {"sub": PERSON, "azp": MCP_CLIENT_ID, "groups": [LOGIN_GROUP, MCP_GROUP]}
EVERYONE_AGREES = a_list_of(VIEWER, OWNER)


def a_standing_invitation() -> BookEntry:
    return BookEntry(
        epoch=EPOCH,
        invitation=OpenInvitation(
            id=INVITATION_ID,
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            owner=OWNER,
            bound_to=CENTRE.id,
            inviter=VIEWER,
        ),
    )


def an_accept(place: PlaceRef = CENTRE) -> JsonObject:
    return AcceptInvitationArguments(place=place, invitation=INVITATION_ID, epoch=EPOCH).model_dump(mode="json")


def a_decline(place: PlaceRef = CENTRE) -> JsonObject:
    return DeclineInvitationArguments(
        place=place, invitation=INVITATION_ID, epoch=EPOCH, reason=DeclineInvitationReason.BUSY
    ).model_dump(mode="json")


def accept_refused(refusal: AcceptInvitationRefusal) -> ToolOutcome:
    return ToolOutcome(AcceptInvitationRefused(refused=refusal).model_dump_json(), is_error=True)


def decline_refused(refusal: DeclineInvitationRefusal) -> ToolOutcome:
    return ToolOutcome(DeclineInvitationRefused(refused=refusal).model_dump_json(), is_error=True)


def opening(book: CentreBook) -> Callable[[], AbstractContextManager[CentreBook]]:
    @contextmanager
    def open_book() -> Generator[CentreBook]:
        yield book

    return open_book


@contextmanager
def served_centre(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    open_centre_book: Callable[[], AbstractContextManager[CentreBook]],
    *,
    sharing_list: SharingList | None = EVERYONE_AGREES,
    place_store: AgentPlaceStore | None = None,
    as_a_person: bool = False,
) -> Generator[Callable[[str, JsonObject], ToolOutcome]]:
    """The app on a loopback port, where the owner holds a live session, and the call of a tool as the agent, or as a
    person who signed in, which answers the tool's outcome."""
    served = composed_app(
        build_directory,
        issuer,
        place_store=place_store,
        live_accounts=these_accounts_are_live(OWNER),
        sharing_list=lambda: sharing_list,
        open_centre_book=open_centre_book,
    )
    if as_a_person:
        sign_in(served.client(), issuer, PERSON, member_claims(groups=(LOGIN_GROUP, MCP_GROUP)))
        token = resource_token(issuer, mcp_url, PERSON, A_PERSONS_TOKEN)
    else:
        token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
    with bound_loopback_socket() as listener, serving_on_loopback(served.app, listener):
        port = listener.getsockname()[1]

        def call(name: str, arguments: JsonObject) -> ToolOutcome:
            outcome = tool_called_by(port, mcp_url, token, name, arguments, None)
            assert isinstance(outcome, ToolOutcome)
            return outcome

        yield call


def test_an_agent_finds_the_accept_and_decline_tools_beside_ask(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    served = composed_app(build_directory, issuer)
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
    with bound_loopback_socket() as listener, serving_on_loopback(served.app, listener):
        declared: tuple[ToolDeclaration, ...] = tools_declared_to(listener.getsockname()[1], mcp_url, token)

    assert {tool.name for tool in declared} == {"ask", ACCEPT_INVITATION_TOOL, DECLINE_INVITATION_TOOL}


@pytest.mark.parametrize(
    ("book", "sharing_list", "place", "as_a_person", "place_store", "refusal"),
    [
        pytest.param(
            InMemoryBook({AGENT_SUBJECT: a_standing_invitation()}),
            None,
            CENTRE,
            False,
            None,
            AcceptInvitationRefusal.NO_SHARING_LIST,
            id="no-sharing-list-leaves-the-invitation-standing",
        ),
        pytest.param(
            InMemoryBook(),
            EVERYONE_AGREES,
            CENTRE,
            False,
            None,
            AcceptInvitationRefusal.STALE_INVITATION,
            id="no-invitation-is-stale",
        ),
        pytest.param(
            InMemoryBook({AGENT_SUBJECT: a_standing_invitation()}),
            EVERYONE_AGREES,
            OTHER_PLACE,
            False,
            None,
            AcceptInvitationRefusal.STALE_INVITATION,
            id="another-place-is-stale",
        ),
        pytest.param(
            InMemoryBook({AGENT_SUBJECT: a_standing_invitation()}),
            EVERYONE_AGREES,
            CENTRE,
            True,
            None,
            AcceptInvitationRefusal.STALE_INVITATION,
            id="a-persons-token-is-stale",
        ),
        pytest.param(
            InMemoryBook({AGENT_SUBJECT: a_standing_invitation()}),
            EVERYONE_AGREES,
            CENTRE,
            False,
            LeaseFactsLosingPlaceStore(),
            AcceptInvitationRefusal.STALE_INVITATION,
            id="a-lease-without-facts-is-stale",
        ),
    ],
)
def test_an_accept_that_changes_nothing_answers_its_refusal_and_writes_nothing(
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    book: InMemoryBook,
    sharing_list: SharingList | None,
    place: PlaceRef,
    place_store: AgentPlaceStore | None,
    refusal: AcceptInvitationRefusal,
    *,
    as_a_person: bool,
) -> None:
    with served_centre(
        build_directory,
        issuer,
        mcp_url,
        opening(book),
        sharing_list=sharing_list,
        place_store=place_store,
        as_a_person=as_a_person,
    ) as call:
        outcome = call(ACCEPT_INVITATION_TOOL, an_accept(place))

    assert (outcome, book.saved, book.seatings) == (accept_refused(refusal), [], [])


@pytest.mark.parametrize(
    ("book", "place", "as_a_person"),
    [
        pytest.param(InMemoryBook(), CENTRE, False, id="no-invitation"),
        pytest.param(InMemoryBook({AGENT_SUBJECT: a_standing_invitation()}), OTHER_PLACE, False, id="another-place"),
        pytest.param(InMemoryBook({AGENT_SUBJECT: a_standing_invitation()}), CENTRE, True, id="a-persons-token"),
    ],
)
def test_a_decline_that_finds_no_invitation_is_refused_stale_and_writes_nothing(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, book: InMemoryBook, place: PlaceRef, *, as_a_person: bool
) -> None:
    with served_centre(build_directory, issuer, mcp_url, opening(book), as_a_person=as_a_person) as call:
        outcome = call(DECLINE_INVITATION_TOOL, a_decline(place))

    assert (outcome, book.saved) == (decline_refused(DeclineInvitationRefusal.STALE_INVITATION), [])


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        pytest.param(ACCEPT_INVITATION_TOOL, an_accept(), id="an-accept"),
        pytest.param(DECLINE_INVITATION_TOOL, a_decline(), id="a-decline"),
    ],
)
def test_a_book_that_fails_during_an_answer_ends_it_as_the_fronts_tool_error(
    build_directory: Path, issuer: FakeIssuer, mcp_url: str, tool: str, arguments: JsonObject
) -> None:
    with served_centre(build_directory, issuer, mcp_url, a_book_that_fails_to_lock) as call:
        outcome = call(tool, arguments)

    assert outcome == ToolOutcome(TOOL_FAILED_TEXT, is_error=True)
