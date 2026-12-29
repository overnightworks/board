"""Two owners' agents under `board serve` over a migrated database, pressed by crafted requests: an agent is called and
sent away by its owner and by a member of exactly that owner's callers group, anyone else is refused with nothing
written, the groups the issuer holds at the press decide it, also while a read still shows the ones held before, and an
agent's token opens no person route."""

from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest
from agents.calling import BookEntry, ControlRefusal, callers_group
from agents.member import STANDING_URI

from board.web.calling import CENTRE_AGENT_CALL_PATH, CENTRE_AGENT_SEND_AWAY_PATH, CENTRE_AGENTS_PATH, Press
from tests.support.calling import (
    AGENT_NAME,
    MEMBER_OF_THE_OWNERS_GROUP,
    OWNER,
    SAME_ORIGIN,
    VIEWER,
    ServedCentre,
    everyone_agrees,
    put_in_the_book,
    row_key_of,
    serve_the_centre,
    signed_in,
    the_book_holds,
    the_seats_hold,
)
from tests.support.mcp import (
    AGENT_SUBJECT,
    listening_on,
    request_to_loopback,
    resource_token,
    standing_read_by,
)
from tests.support.people import seat_account, seed_account
from tests.support.sign_in import AGENT_GROUP, LOGIN_GROUP, MCP_GROUP, member_claims

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

SECOND_OWNER = "second-owner-account"
SECOND_AGENT = "second-agent"
SECOND_AGENT_NAME = "Dvorak"
OWNED_BY = {AGENT_SUBJECT: (OWNER, AGENT_NAME), SECOND_AGENT: (SECOND_OWNER, SECOND_AGENT_NAME)}

NO_GROUP = (LOGIN_GROUP,)
BOTH_OWNERS_GROUPS = (*MEMBER_OF_THE_OWNERS_GROUP, callers_group(SECOND_OWNER))
THE_PARENT_GROUP = (LOGIN_GROUP, callers_group(OWNER).rpartition("/")[0])
A_SUBGROUP = (LOGIN_GROUP, f"{callers_group(OWNER)}/sub")

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def serve_two_owners(
    database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    body: Callable[[ServedCentre], None],
) -> None:
    """`serve_the_centre` with a second owner's second agent, which listens too: both owners hold a live session, and
    the list says yes for everyone."""
    seed_account(database, SECOND_OWNER, sessions=1)

    def run(centre: ServedCentre) -> None:
        claims = {"agent_owner": SECOND_OWNER, "agent_name": SECOND_AGENT_NAME}
        with listening_on(centre.port, resource_token(issuer, mcp_url, SECOND_AGENT, claims), STANDING_URI):
            body(centre)

    serve_the_centre(database, build_directory, issuer, mcp_url, run, **everyone_agrees(VIEWER, OWNER, SECOND_OWNER))


def seat(agent: str) -> None:
    """The seat of `agent`, to whose stay both owners are admitted, as an accept admits whoever is present."""
    owner, name = OWNED_BY[agent]
    put_in_the_book(BookEntry(epoch=3), agent)
    seat_account(agent, owner=owner, name=name, admitted=(OWNER, SECOND_OWNER))


@dataclass(frozen=True)
class Attempt:
    """A person's press on one agent: who presses, the groups the issuer holds her in as she reads the control and, when
    they change in between, at the press, what the control lists to her and whether the press goes through."""

    person: str
    groups: tuple[str, ...]
    press: Press
    agent: str
    allowed: bool
    lists: tuple[str, ...] = ()
    shown: bool = True
    groups_at_the_press: tuple[str, ...] | None = None


ONLY_THE_FIRST = (AGENT_NAME,)
ONLY_THE_SECOND = (SECOND_AGENT_NAME,)


@pytest.mark.parametrize(
    "attempt",
    [
        pytest.param(
            Attempt(OWNER, NO_GROUP, Press.CALL, AGENT_SUBJECT, allowed=True, lists=ONLY_THE_FIRST),
            id="an-owner-in-no-group-calls-her-own-agent",
        ),
        pytest.param(
            Attempt(OWNER, NO_GROUP, Press.CALL, SECOND_AGENT, allowed=False, lists=ONLY_THE_FIRST),
            id="an-owner-in-no-group-may-not-call-another-owners-agent",
        ),
        pytest.param(
            Attempt(VIEWER, MEMBER_OF_THE_OWNERS_GROUP, Press.CALL, SECOND_AGENT, allowed=False, lists=ONLY_THE_FIRST),
            id="a-member-of-an-owners-group-may-not-call-another-owners-agent",
        ),
        pytest.param(
            Attempt(
                VIEWER, MEMBER_OF_THE_OWNERS_GROUP, Press.SEND_AWAY, SECOND_AGENT, allowed=False, lists=ONLY_THE_FIRST
            ),
            id="a-member-of-an-owners-group-may-not-send-another-owners-agent-away",
        ),
        pytest.param(
            Attempt(VIEWER, THE_PARENT_GROUP, Press.CALL, AGENT_SUBJECT, allowed=False, shown=False),
            id="a-member-of-the-parent-group-alone-may-not-call-the-first-agent",
        ),
        pytest.param(
            Attempt(VIEWER, THE_PARENT_GROUP, Press.CALL, SECOND_AGENT, allowed=False, shown=False),
            id="a-member-of-the-parent-group-alone-may-not-call-the-second-agent",
        ),
        pytest.param(
            Attempt(VIEWER, A_SUBGROUP, Press.CALL, AGENT_SUBJECT, allowed=False, shown=False),
            id="a-member-of-a-subgroup-alone-may-not-call",
        ),
        pytest.param(
            Attempt(
                VIEWER,
                MEMBER_OF_THE_OWNERS_GROUP,
                Press.CALL,
                AGENT_SUBJECT,
                allowed=False,
                lists=ONLY_THE_FIRST,
                groups_at_the_press=NO_GROUP,
            ),
            id="a-person-removed-after-the-read-may-not-call",
        ),
        pytest.param(
            Attempt(
                VIEWER,
                MEMBER_OF_THE_OWNERS_GROUP,
                Press.SEND_AWAY,
                AGENT_SUBJECT,
                allowed=False,
                lists=ONLY_THE_FIRST,
                groups_at_the_press=NO_GROUP,
            ),
            id="a-person-removed-after-the-read-may-not-send-away",
        ),
        pytest.param(
            Attempt(
                VIEWER,
                NO_GROUP,
                Press.CALL,
                AGENT_SUBJECT,
                allowed=True,
                shown=False,
                groups_at_the_press=MEMBER_OF_THE_OWNERS_GROUP,
            ),
            id="a-person-added-after-the-read-calls",
        ),
        pytest.param(
            Attempt(
                VIEWER,
                NO_GROUP,
                Press.SEND_AWAY,
                AGENT_SUBJECT,
                allowed=True,
                shown=False,
                groups_at_the_press=MEMBER_OF_THE_OWNERS_GROUP,
            ),
            id="a-person-added-after-the-read-sends-away",
        ),
        pytest.param(
            Attempt(
                VIEWER,
                BOTH_OWNERS_GROUPS,
                Press.CALL,
                AGENT_SUBJECT,
                allowed=True,
                lists=(AGENT_NAME, SECOND_AGENT_NAME),
            ),
            id="a-member-of-both-owners-groups-calls-the-first-agent",
        ),
        pytest.param(
            Attempt(
                VIEWER,
                BOTH_OWNERS_GROUPS,
                Press.CALL,
                SECOND_AGENT,
                allowed=True,
                lists=(AGENT_NAME, SECOND_AGENT_NAME),
            ),
            id="a-member-of-both-owners-groups-calls-the-second-agent",
        ),
        pytest.param(
            Attempt(SECOND_OWNER, NO_GROUP, Press.SEND_AWAY, AGENT_SUBJECT, allowed=False, lists=ONLY_THE_SECOND),
            id="the-second-owner-may-not-send-the-first-owners-agent-away",
        ),
        pytest.param(
            Attempt(OWNER, NO_GROUP, Press.SEND_AWAY, SECOND_AGENT, allowed=False, lists=ONLY_THE_FIRST),
            id="the-first-owner-may-not-send-the-second-owners-agent-away",
        ),
        pytest.param(
            Attempt(SECOND_OWNER, NO_GROUP, Press.CALL, AGENT_SUBJECT, allowed=False, lists=ONLY_THE_SECOND),
            id="the-second-owner-may-not-call-the-first-owners-agent",
        ),
    ],
)
def test_the_owner_of_an_agent_decides_who_may_press_it(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    attempt: Attempt,
) -> None:
    def act(centre: ServedCentre) -> None:
        if attempt.press is Press.SEND_AWAY:
            seat(attempt.agent)
        with signed_in(centre.port, issuer, attempt.person, attempt.groups) as client:
            control = client.get(CENTRE_AGENTS_PATH).json()
            seats, entry = the_seats_hold(), the_book_holds(attempt.agent)
            if attempt.groups_at_the_press is not None:
                issuer.subject_claims[attempt.person] = dict(member_claims(groups=attempt.groups_at_the_press))
                # A read shows the groups held from the one before it.
                assert client.get(CENTRE_AGENTS_PATH).json() == control
            press = centre.press if attempt.press is Press.CALL else centre.send_away

            answer = press(attempt.agent, client)
            if attempt.groups_at_the_press is not None:
                # The press's fresh groups replace the held ones.
                rows_after = client.get(CENTRE_AGENTS_PATH).json()["rows"]
                assert [row["name"] for row in rows_after] == ([AGENT_NAME] if attempt.allowed else [])

        assert ([row["name"] for row in control["rows"]], control["shown"]) == (list(attempt.lists), attempt.shown)
        if not attempt.allowed:
            assert (answer.status_code, answer.json()) == (
                HTTPStatus.CONFLICT,
                {"refusal": ControlRefusal.NOT_ALLOWED},
            )
            assert (the_seats_hold(), the_book_holds(attempt.agent)) == (seats, entry)
        elif attempt.press is Press.CALL:
            invitation = the_book_holds(attempt.agent).invitation
            assert answer.status_code == HTTPStatus.OK
            assert invitation is not None
            assert (invitation.inviter, invitation.owner) == (attempt.person, OWNED_BY[attempt.agent][0])
        else:
            assert answer.status_code == HTTPStatus.OK
            assert (the_seats_hold(), the_book_holds(attempt.agent)) == ({}, BookEntry(epoch=entry.epoch + 1))

    serve_two_owners(migrated_database, build_directory, issuer, mcp_url, act)


@pytest.mark.parametrize(
    ("method", "path"),
    [
        pytest.param("GET", CENTRE_AGENTS_PATH, id="the-read"),
        pytest.param("POST", CENTRE_AGENT_CALL_PATH, id="the-call"),
        pytest.param("POST", CENTRE_AGENT_SEND_AWAY_PATH, id="the-send-away"),
    ],
)
def test_an_agents_token_opens_no_person_route_even_for_an_agent_in_an_owners_group(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    method: str,
    path: str,
) -> None:
    def act(centre: ServedCentre) -> None:
        if path == CENTRE_AGENT_SEND_AWAY_PATH:
            seat(AGENT_SUBJECT)
        claims = {"agent_owner": SECOND_OWNER, "groups": [AGENT_GROUP, MCP_GROUP, callers_group(OWNER)]}
        token = resource_token(issuer, mcp_url, SECOND_AGENT, claims)
        assert list(standing_read_by(centre.port, mcp_url, token).standings) == []
        seats, entry = the_seats_hold(), the_book_holds()

        address = path.format(key=row_key_of(centre.app, AGENT_SUBJECT))
        answer = request_to_loopback(method, centre.port, address, token, **SAME_ORIGIN)

        assert answer.status_code == HTTPStatus.UNAUTHORIZED
        assert (the_seats_hold(), the_book_holds()) == (seats, entry)

    serve_two_owners(migrated_database, build_directory, issuer, mcp_url, act)
