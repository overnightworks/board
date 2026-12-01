import os
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests.support.scratch_database import scratch_database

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
def board_address(worker_id: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    """The address of `board serve` on a free port over a database that `board migrate` brought to head, its page
    built by `make frontend`."""
    port = free_port()
    with scratch_database(worker_id, tmp_path_factory.mktemp("database")) as database:
        environment = {**os.environ, "PYTHONPATH": str(SOURCE_DIRECTORY), **database.environment}
        board = [sys.executable, "-m", "board.host.main"]
        subprocess.run([*board, "migrate"], env=environment, check=True, stdout=subprocess.DEVNULL)
        with subprocess.Popen(
            [*board, "serve", "--host", LOOPBACK_HOST, "--port", str(port)],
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
