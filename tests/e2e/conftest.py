import os
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

LOOPBACK_HOST = "127.0.0.1"
SOURCE_DIRECTORY = Path(__file__).parents[2] / "src"
# The line the server writes once it accepts connections.
LISTENING_EVENT = "server_listen.started"
SERVER_STOP_TIMEOUT_SECONDS = 10


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind((LOOPBACK_HOST, 0))
        return int(probe.getsockname()[1])


@pytest.fixture(scope="session")
def board_address() -> Iterator[str]:
    """The address of the `board` command running on a free port, its page built by `make frontend`."""
    port = free_port()
    environment = {**os.environ, "PYTHONPATH": str(SOURCE_DIRECTORY)}
    with subprocess.Popen(
        [sys.executable, "-m", "board.host.main", "--host", LOOPBACK_HOST, "--port", str(port)],
        stdout=subprocess.PIPE,
        text=True,
        env=environment,
    ) as server:
        try:
            assert server.stdout is not None
            for line in server.stdout:
                if LISTENING_EVENT in line:
                    break
            else:
                pytest.fail("the board command ended before it listened")
            # Reading on keeps the pipe from filling, which would block the server on its next log line.
            threading.Thread(target=server.stdout.read, daemon=True).start()
            yield f"http://{LOOPBACK_HOST}:{port}"
        finally:
            server.terminate()
            server.wait(timeout=SERVER_STOP_TIMEOUT_SECONDS)
