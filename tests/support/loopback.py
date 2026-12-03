"""The loopback address tests listen on or point at, and a server that says when it listens."""

import socket
import threading

import uvicorn

LOOPBACK_HOST = "127.0.0.1"
SERVER_START_DEADLINE_SECONDS = 20
SERVER_STOP_TIMEOUT_SECONDS = 10


def free_port() -> int:
    """A port nobody listens on, free at the time of the call."""
    with socket.socket() as probe:
        probe.bind((LOOPBACK_HOST, 0))
        return int(probe.getsockname()[1])


def bound_loopback_socket() -> socket.socket:
    """A socket bound to a free loopback port, whose port stays taken until it is closed."""
    listener = socket.socket()
    listener.bind((LOOPBACK_HOST, 0))
    return listener


class SignalingServer(uvicorn.Server):
    """A uvicorn server that sets `settled` when its startup or its run ends, whether it listens or not: a waiter wakes
    without polling and reads `started` to tell the two apart."""

    def __init__(self, config: uvicorn.Config, settled: threading.Event | None = None) -> None:
        super().__init__(config)
        self.settled = settled or threading.Event()

    async def startup(self, sockets: list[socket.socket] | None = None) -> None:
        try:
            await super().startup(sockets=sockets)
        finally:
            self.settled.set()

    def run(self, sockets: list[socket.socket] | None = None) -> None:
        try:
            super().run(sockets=sockets)
        finally:
            self.settled.set()

    def wait_until_started(self) -> bool:
        """Whether the server listens, once its startup has ended or the deadline has passed."""
        self.settled.wait(SERVER_START_DEADLINE_SECONDS)
        return self.started
