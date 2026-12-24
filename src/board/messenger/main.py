"""The command line: `board-messenger` keeps the agent account's seat at Board and reports what waits on its owner, two
loops that share the account's token, until its process is stopped. A refusal it cannot wait out ends it with one stderr
line per cause and exit 1."""

import asyncio
import signal
import sys
from functools import partial
from typing import TYPE_CHECKING, Final

import logline
from agents.mcp_wire import MCP_ENDPOINT_PATH
from agents.member_outcomes import leaves_of

from board.config.secret_files import StartRefusedError
from board.config.settings import read_messenger_settings
from board.messenger.account import agent_token, seconds_since_boot
from board.messenger.inbox import read_inbox
from board.messenger.outage import MessengerEndedError
from board.messenger.seat import keep_the_seat
from board.messenger.sweep import keep_reporting

if TYPE_CHECKING:
    from collections.abc import Callable

    from board.config.settings import MessengerSettings
    from board.messenger.seat import Wait

# The most one read of the inbox may take.
_READ_SECONDS: Final = 45.0


async def _run(
    settings: MessengerSettings,
    *,
    wait: Wait,
    clock: Callable[[], float],
    sweep_wait: Wait,
    sweep_clock: Callable[[], float],
) -> None:
    url = f"{settings.origin}{MCP_ENDPOINT_PATH}"
    read = partial(read_inbox, seconds=_READ_SECONDS)
    try:
        async with agent_token(settings, clock=clock) as token, asyncio.TaskGroup() as loops:
            loops.create_task(keep_the_seat(url, token, wait=wait))
            loops.create_task(
                keep_reporting(url, token, settings.client_id, read=read, wait=sweep_wait, clock=sweep_clock)
            )
    except* (StartRefusedError, MessengerEndedError) as ended:
        # Both loops can meet one cause, such as the secret file, which is named once.
        causes = dict.fromkeys(str(cause) for cause in leaves_of(ended))
        raise MessengerEndedError("\n".join(causes)) from None


def main(
    *,
    wait: Wait = asyncio.sleep,
    clock: Callable[[], float] = seconds_since_boot,
    sweep_wait: Wait = asyncio.sleep,
    sweep_clock: Callable[[], float] = seconds_since_boot,
) -> None:
    logline.configure("board-messenger")
    try:
        settings = read_messenger_settings()
        asyncio.run(_run(settings, wait=wait, clock=clock, sweep_wait=sweep_wait, sweep_clock=sweep_clock))
    except (StartRefusedError, MessengerEndedError) as ended:
        sys.exit(str(ended))
    except KeyboardInterrupt:
        # Ctrl-C on a hand-run messenger is a stop, not a defect.
        sys.exit(128 + signal.SIGINT)


if __name__ == "__main__":
    main()
