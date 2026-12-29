"""One round over the kept token: it renews the token, opens a session, runs what its caller does in it and answers the
failures that ended the round. A token Board refused is dropped."""

from typing import TYPE_CHECKING

from agents.mcp_client import LATE_ANSWER_ERRORS
from agents.member_outcomes import CallFailure, leaves_of

from board.messenger.outage import is_refused_token

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from contextlib import AbstractAsyncContextManager

    from agents.mcp_client import KeptToken
    from pydantic import SecretStr

type OpenSession[Session] = Callable[[str, Callable[[], SecretStr]], AbstractAsyncContextManager[Session]]


async def run_round[Session](
    url: str, token: KeptToken, *, open_session: OpenSession[Session], run: Callable[[Session], Awaitable[None]]
) -> tuple[Exception, ...]:
    """Runs `run` in a session of its own at Board's endpoint `url`; none for a good round. An error that says nothing
    of the way to Board is raised."""
    failures: tuple[Exception, ...] = ()
    try:
        await token.renewed()
        async with open_session(url, token.bearer) as session:
            await run(session)
    # A connection lost under a call reaches it as a bare cancellation, which this lets pass; the failure follows when
    # the session ends.
    except* (CallFailure, *LATE_ANSWER_ERRORS) as group:
        failures = tuple(leaves_of(group))
    if any(is_refused_token(failure) for failure in failures):
        token.drop()
    return failures
