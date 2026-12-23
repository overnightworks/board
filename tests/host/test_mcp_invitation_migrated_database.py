"""The agent's answers to an invitation composed by `board serve` over a migrated database: a standing accept seats the
agent in one transaction with the book entry and wakes its listen, an accept agents refuses ends the call as agents says
or changes nothing, and a decline ends the call busy."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.calling import BookEntry, CallOutcome, ControlOutcome, ControlRowState
from agents.member import (
    ACCEPT_INVITATION_TOOL,
    DECLINE_INVITATION_TOOL,
    LARGEST_KEEP_DAYS,
    STANDING_URI,
    AcceptInvitationRefusal,
    AcceptInvitationRefused,
    DeclineInvitationRefusal,
    DeclineInvitationRefused,
    Standing,
    StandingState,
)
from agents.tools import ToolOutcome

from board.web.centre import CENTRE
from tests.support.calling import (
    AGENT_NAME,
    OWNER,
    VIEWER,
    ServedCentre,
    WakeRecordingPlaceStore,
    a_list_of,
    accept_arguments,
    an_open_call,
    decline_arguments,
    everyone_agrees,
    put_in_the_book,
    serve_the_centre,
    the_book_holds,
    the_owner_leaves,
    the_place_store,
)
from tests.support.mcp import AGENT_SUBJECT
from tests.support.people import held
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from pathlib import Path

    from agents.sharing import SharingList
    from agents.turn import JsonObject
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

EPOCH = 2
SEATS = "SELECT account_id, owner_account_id, name, keep_days FROM centre_seats"
ADMISSIONS = "SELECT agent_account_id, person_account_id FROM centre_admissions ORDER BY person_account_id"

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def seats_written(database: ScratchDatabase) -> list[tuple[str, str, str, int | None]]:
    return database.rows(SEATS)


@pytest.mark.parametrize(
    "keep_days",
    [
        pytest.param(30, id="with-a-keep-period"),
        pytest.param(LARGEST_KEEP_DAYS, id="with-the-largest-keep-period"),
        pytest.param(None, id="without-a-keep-period"),
    ],
)
def test_a_standing_accept_seats_the_agent_with_its_owner_name_and_keep_days_in_one_step_with_the_book(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str, keep_days: int | None
) -> None:
    store = WakeRecordingPlaceStore()

    def accept(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=EPOCH))

        answer = centre.answer(ACCEPT_INVITATION_TOOL, accept_arguments(epoch=EPOCH, keep_days=keep_days))
        pulse = centre.listen.next_pulse()
        window = centre.window()

        assert answer == ToolOutcome(
            Standing(place=CENTRE, state=StandingState.ACTIVE).model_dump_json(), is_error=False
        )
        assert list(centre.standing().standings) == [Standing(place=CENTRE, state=StandingState.ACTIVE)]
        assert window is not None
        assert window.generation
        assert seats_written(migrated_database) == [(AGENT_SUBJECT, OWNER, AGENT_NAME, keep_days)]
        assert migrated_database.rows(ADMISSIONS) == [(AGENT_SUBJECT, OWNER), (AGENT_SUBJECT, VIEWER)]
        assert the_book_holds() == BookEntry(epoch=EPOCH)
        assert (pulse, store.standings_woken()) == (STANDING_URI, [AGENT_SUBJECT])

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        accept,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


def test_each_stay_reads_a_window_generation_of_its_own(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    generations: list[str] = []

    def stay_twice(centre: ServedCentre) -> None:
        epoch = EPOCH
        for _ in range(2):
            put_in_the_book(an_open_call(epoch=epoch))
            centre.answer(ACCEPT_INVITATION_TOOL, accept_arguments(epoch=epoch))
            window = centre.window()
            assert window is not None
            generations.append(window.generation)
            assert centre.send_away().status_code == HTTPStatus.OK
            epoch = the_book_holds().epoch

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, stay_twice, **everyone_agrees(VIEWER, OWNER))

    assert len(set(generations)) == 2


def test_an_accept_from_before_the_send_away_is_stale_and_leaves_no_seat_and_the_book_as_it_was(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def accept_after_the_send_away(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=EPOCH))
        centre.answer(ACCEPT_INVITATION_TOOL, accept_arguments(epoch=EPOCH))
        assert centre.send_away().status_code == HTTPStatus.OK
        put_in_the_book(an_open_call(epoch=the_book_holds().epoch))
        before = the_book_holds()

        answer = centre.answer(ACCEPT_INVITATION_TOOL, accept_arguments(epoch=EPOCH))

        assert answer == ToolOutcome(
            AcceptInvitationRefused(refused=AcceptInvitationRefusal.STALE_INVITATION).model_dump_json(), is_error=True
        )
        assert (seats_written(migrated_database), the_book_holds()) == ([], before)

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        accept_after_the_send_away,
        **everyone_agrees(VIEWER, OWNER),
    )


@dataclass(frozen=True)
class RefusedAccept:
    """An accept agents refuses and what it leaves: the refusal, how the call ended (none when it stands), the inviter's
    row, and the list the accept is judged on."""

    refusal: AcceptInvitationRefusal
    ended: CallOutcome | None
    row: tuple[str, str | None]
    arguments: JsonObject
    sharing_list: SharingList | None
    owner_leaves: bool = False


def ended_as(entry: BookEntry, outcome: CallOutcome) -> bool:
    """Whether the entry is the epoch alone and the viewer's call that ended as `outcome`."""
    ended = entry.ended_call
    return ended is not None and (entry.epoch, entry.invitation, ended.inviter, ended.outcome) == (
        EPOCH,
        None,
        VIEWER,
        outcome,
    )


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            RefusedAccept(
                AcceptInvitationRefusal.NOT_EVERYONE_AGREED,
                CallOutcome.NOT_EVERYONE_AGREED,
                (ControlRowState.ENDED, ControlOutcome.NOT_EVERYONE_AGREED),
                accept_arguments(epoch=EPOCH),
                a_list_of(VIEWER),
            ),
            id="not-everyone-agreed-under-a-no-ends-the-call",
        ),
        pytest.param(
            RefusedAccept(
                AcceptInvitationRefusal.STALE_INVITATION,
                CallOutcome.OWNER_AWAY,
                (ControlRowState.ENDED, ControlOutcome.OWNER_ABSENT),
                accept_arguments(epoch=EPOCH),
                a_list_of(VIEWER, OWNER),
                owner_leaves=True,
            ),
            id="the-owner-left-is-stale-and-the-settle-ended-it-owner-away",
        ),
        pytest.param(
            RefusedAccept(
                AcceptInvitationRefusal.STALE_INVITATION,
                None,
                (ControlRowState.INVITING, None),
                accept_arguments(invitation="another-invitation", epoch=EPOCH),
                a_list_of(VIEWER, OWNER),
            ),
            id="another-invitation-id-is-stale-and-changes-nothing",
        ),
        pytest.param(
            RefusedAccept(
                AcceptInvitationRefusal.STALE_INVITATION,
                None,
                (ControlRowState.INVITING, None),
                accept_arguments(epoch=EPOCH + 1),
                a_list_of(VIEWER, OWNER),
            ),
            id="another-epoch-is-stale-and-changes-nothing",
        ),
    ],
)
def test_an_accept_check_accept_refuses_answers_its_code_and_ends_the_call_as_it_says(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str, case: RefusedAccept
) -> None:
    store = WakeRecordingPlaceStore()

    def accept(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=EPOCH))
        before = the_book_holds()
        if case.owner_leaves:
            the_owner_leaves(migrated_database)

        answer = centre.answer(ACCEPT_INVITATION_TOOL, case.arguments)

        assert answer == ToolOutcome(AcceptInvitationRefused(refused=case.refusal).model_dump_json(), is_error=True)
        after = the_book_holds()
        assert after == before if case.ended is None else ended_as(after, case.ended)
        assert [(state, outcome) for state, _, outcome in centre.rows()] == [case.row]
        assert (seats_written(migrated_database), store.standings_woken()) == (
            [],
            [] if case.ended is None else [AGENT_SUBJECT],
        )

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        accept,
        place_store=the_place_store(store),
        sharing_list=lambda: case.sharing_list,
    )


def test_a_decline_ends_the_call_busy_wakes_the_agents_listen_and_the_inviters_row_reads_busy(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    store = WakeRecordingPlaceStore()

    def decline(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=EPOCH))

        answer = centre.answer(DECLINE_INVITATION_TOOL, decline_arguments(epoch=EPOCH))
        pulse = centre.listen.next_pulse()

        assert answer == ToolOutcome(CENTRE.model_dump_json(), is_error=False)
        assert ended_as(the_book_holds(), CallOutcome.BUSY)
        assert [(state, outcome) for state, _, outcome in centre.rows()] == [
            (ControlRowState.ENDED, ControlOutcome.BUSY)
        ]
        assert (pulse, store.standings_woken(), seats_written(migrated_database)) == (
            STANDING_URI,
            [AGENT_SUBJECT],
            [],
        )

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        decline,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param(decline_arguments(invitation="another-invitation", epoch=EPOCH), id="another-invitation-id"),
        pytest.param(decline_arguments(epoch=EPOCH + 1), id="another-epoch"),
    ],
)
def test_a_decline_of_another_invitation_is_refused_stale_and_changes_nothing(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    arguments: JsonObject,
) -> None:
    store = WakeRecordingPlaceStore()

    def decline(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=EPOCH))
        before = the_book_holds()

        answer = centre.answer(DECLINE_INVITATION_TOOL, arguments)

        assert answer == ToolOutcome(
            DeclineInvitationRefused(refused=DeclineInvitationRefusal.STALE_INVITATION).model_dump_json(),
            is_error=True,
        )
        assert (the_book_holds(), store.standings_woken()) == (before, [])

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        decline,
        place_store=the_place_store(store),
        **everyone_agrees(VIEWER, OWNER),
    )


@pytest.mark.parametrize(
    ("tool", "arguments", "refused"),
    [
        pytest.param(
            ACCEPT_INVITATION_TOOL,
            accept_arguments(epoch=EPOCH),
            AcceptInvitationRefused(refused=AcceptInvitationRefusal.STALE_INVITATION),
            id="an-accept",
        ),
        pytest.param(
            DECLINE_INVITATION_TOOL,
            decline_arguments(epoch=EPOCH),
            DeclineInvitationRefused(refused=DeclineInvitationRefusal.STALE_INVITATION),
            id="a-decline",
        ),
    ],
)
def test_an_answer_that_waits_while_the_agents_account_is_deleted_is_refused_stale_and_leaves_nothing(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    tool: str,
    arguments: JsonObject,
    refused: AcceptInvitationRefused | DeclineInvitationRefused,
) -> None:
    def answer_while_the_account_goes(centre: ServedCentre) -> None:
        put_in_the_book(an_open_call(epoch=EPOCH))

        with ThreadPoolExecutor(max_workers=1) as agent, migrated_database.connect() as eraser, eraser.transaction():
            eraser.execute("SELECT epoch FROM centre_book WHERE agent_account_id = %s FOR UPDATE", [AGENT_SUBJECT])
            answer = agent.submit(centre.answer, tool, arguments)
            wait_for(lambda: migrated_database.waiting_for_a_lock() == 1)
            eraser.execute("DELETE FROM accounts WHERE id = %s", [AGENT_SUBJECT])

        assert answer.result(WAIT_SECONDS) == ToolOutcome(refused.model_dump_json(), is_error=True)
        accounts, _sessions, _cards, book, seats, admissions = held(migrated_database)
        assert AGENT_SUBJECT not in [account_id for account_id, *_ in accounts]
        assert (book, seats, admissions) == ([], [], [])

    serve_the_centre(
        migrated_database,
        build_directory,
        issuer,
        mcp_url,
        answer_while_the_account_goes,
        **everyone_agrees(VIEWER, OWNER),
    )
