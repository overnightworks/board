"""The messenger's loop and what it does with its standing. One round renews the token, opens a session, listens, reads
the standing, answers it and follows the wakes. It takes every seat it is offered and names no keep period."""

import logging
from typing import TYPE_CHECKING, Never, Protocol

from agents.mcp_client import open_member_session
from agents.member import AcceptInvitationArguments, StandingState

from board.messenger.outage import Outage
from board.messenger.round import run_round

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable
    from contextlib import AbstractAsyncContextManager

    from agents.mcp_client import KeptToken
    from agents.member import AcceptInvitationRefusal, MemberStanding
    from agents.member_outcomes import UnrecognisedRefusal

    from board.messenger.round import OpenSession

logger = logging.getLogger(__package__)


class SeatSession(Protocol):
    """What the loop asks of a member session."""

    def listen(self) -> AbstractAsyncContextManager[AsyncIterator[object]]: ...
    async def read_standing(self) -> MemberStanding: ...
    async def accept(
        self, arguments: AcceptInvitationArguments
    ) -> AcceptInvitationRefusal | UnrecognisedRefusal | None: ...


type Wait = Callable[[float], Awaitable[None]]


class Seat:
    """Whether the account sits, as its standing last said; logs the first reading of the process and each change."""

    def __init__(self) -> None:
        self._seated: bool | None = None

    def observed(self, *, seated: bool) -> None:
        if self._seated is None:
            logger.info("messenger.started", extra={"seated": seated})
        elif seated and not self._seated:
            logger.info("messenger.seated")
        elif self._seated and not seated:
            logger.info("messenger.stay_lost")
        self._seated = seated


async def _answer_the_standing(session: SeatSession, seat: Seat) -> None:
    """Accepts each invitation the standing holds. Board wakes the standing after an accept, so the next reading shows
    the seat; a refused accept leaves the invitation for a later reading."""
    standing = await session.read_standing()
    seat.observed(seated=any(held.state is not StandingState.INVITED for held in standing.standings))
    for held in standing.standings:
        if held.invitation is None:
            continue
        refusal = await session.accept(
            AcceptInvitationArguments(place=held.place, invitation=held.invitation.id, epoch=held.invitation.epoch)
        )
        if refusal is not None:
            logger.info("messenger.accept_refused", extra={"code": refusal.value})


async def keep_the_seat(
    url: str, token: KeptToken, *, wait: Wait, open_session: OpenSession[SeatSession] = open_member_session
) -> Never:
    """Rounds without end at Board's endpoint `url`; raises `MessengerEndedError` on a failure no wait mends."""
    seat, outage = Seat(), Outage()

    async def follow_the_wakes(session: SeatSession) -> None:
        async with session.listen() as wakes:
            # Read after the listen began, so that no change between two rounds is missed.
            await _answer_the_standing(session, seat)
            outage.over()
            async for _ in wakes:
                await _answer_the_standing(session, seat)

    while True:
        failures = await run_round(url, token, open_session=open_session, run=follow_the_wakes)
        if failures:
            await wait(outage.next_wait(failures))
