"""The command line: `board-messenger` keeps the agent account's seat at Board until its process is stopped. A refusal
it cannot wait out ends it with one stderr line per cause and exit 1."""

import asyncio
import signal
import sys
from typing import TYPE_CHECKING, Never

import logline
from agents.mcp_wire import MCP_ENDPOINT_PATH

from board.config.secret_files import StartRefusedError
from board.config.settings import read_messenger_settings
from board.messenger.account import agent_token, seconds_since_boot
from board.messenger.outage import MessengerEndedError
from board.messenger.seat import keep_the_seat

if TYPE_CHECKING:
    from collections.abc import Callable

    from board.config.settings import MessengerSettings
    from board.messenger.seat import Wait


async def _run(settings: MessengerSettings, *, wait: Wait, clock: Callable[[], float]) -> Never:
    async with agent_token(settings, clock=clock) as token:
        await keep_the_seat(f"{settings.origin}{MCP_ENDPOINT_PATH}", token, wait=wait)


def main(*, wait: Wait = asyncio.sleep, clock: Callable[[], float] = seconds_since_boot) -> None:
    logline.configure("board-messenger")
    try:
        asyncio.run(_run(read_messenger_settings(), wait=wait, clock=clock))
    except (StartRefusedError, MessengerEndedError) as ended:
        sys.exit(str(ended))
    except KeyboardInterrupt:
        # Ctrl-C on a hand-run messenger is a stop, not a defect.
        sys.exit(128 + signal.SIGINT)


if __name__ == "__main__":
    main()
