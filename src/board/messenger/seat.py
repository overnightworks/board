"""The messenger's loop: one round renews the token, opens a session, listens on its standing and follows the wakes."""

from typing import TYPE_CHECKING, Never

from agents.mcp_client import open_member_session
from agents.mcp_client.fold import LATE_ANSWER_ERRORS, leaves_of
from agents.member_outcomes import CallFailure

from board.messenger.outage import Outage, is_refused_token

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from agents.mcp_client import KeptToken

type Wait = Callable[[float], Awaitable[None]]


async def keep_the_seat(url: str, token: KeptToken, *, wait: Wait) -> Never:
    outage = Outage()
    while True:
        failures: tuple[Exception, ...] = ()
        try:
            await token.renewed()
            async with open_member_session(url, token.bearer) as session, session.listen() as wakes:
                await session.read_standing()
                outage.over()
                async for _ in wakes:
                    await session.read_standing()
        # A connection lost under a call reaches it as a bare cancellation, which this lets pass; the failure
        # follows when the session ends.
        except* (CallFailure, *LATE_ANSWER_ERRORS) as group:
            failures = tuple(leaves_of(group))
        if failures:
            if any(is_refused_token(failure) for failure in failures):
                token.drop()
            await wait(outage.next_wait(failures))
