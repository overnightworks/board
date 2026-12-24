"""The agent account the messenger acts as: the token it mints from its secret file by the client-credentials grant and
keeps until it is due, and the clock that ages it."""

import time
from contextlib import asynccontextmanager
from functools import partial
from typing import TYPE_CHECKING, Final

from agents.http_client import policy_client
from agents.mcp_client import KeptToken, claims_of, client_credentials_token
from agents.member_outcomes import UnusableAnswer
from agents.turn import Principal

from board.config.secret_files import read_secret_file
from board.config.settings import MESSENGER_SECRET_FILE_SETTING
from board.messenger.outage import MessengerEndedError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    import httpx2
    from agents.mcp_client import GrantedToken
    from pydantic import SecretStr

    from board.config.settings import MessengerSettings

# The grant's only bound.
_TOKEN_SECONDS: Final = 10


def seconds_since_boot() -> float:
    """Seconds since the machine started, standby included, so that a token that lapsed while the PC slept is due."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def owner_of(bearer: SecretStr, client_id: str) -> Principal:
    """The owner of the account as its token `bearer` names him; raises `MessengerEndedError` for a token that names
    none."""
    claims = claims_of(bearer)
    if claims.owner is None:
        raise MessengerEndedError(f"the token of {client_id} names no owner")
    return Principal(iss=claims.principal.iss, sub=claims.owner)


async def _granted_token(client: httpx2.AsyncClient, settings: MessengerSettings) -> GrantedToken:
    """A token of the account, which names its owner. The secret is read for this one grant."""
    try:
        granted = await client_credentials_token(
            client,
            str(settings.token_endpoint),
            client_id=settings.client_id,
            client_secret=read_secret_file(settings.client_secret_file, MESSENGER_SECRET_FILE_SETTING),
            scope=settings.scope,
        )
        owner_of(granted.value, settings.client_id)
    except UnusableAnswer:
        line = f"the realm's token endpoint granted no usable token for {settings.client_id}"
        raise MessengerEndedError(line) from None
    return granted


@asynccontextmanager
async def agent_token(settings: MessengerSettings, *, clock: Callable[[], float]) -> AsyncGenerator[KeptToken]:
    """The account's token, kept in memory and nowhere else."""
    async with policy_client(timeout=_TOKEN_SECONDS) as client:
        yield KeptToken(partial(_granted_token, client, settings), clock=clock)
