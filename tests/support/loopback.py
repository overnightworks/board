"""The loopback address tests listen on or point at, and a server that says when it listens."""

import socket
import threading
from contextlib import AbstractContextManager, contextmanager
from typing import TYPE_CHECKING

import httpx2
import uvicorn

if TYPE_CHECKING:
    from collections.abc import Generator

    from fastapi import FastAPI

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


class ToLoopback(httpx2.AsyncBaseTransport):
    """Sends a request, whatever address it names, to a port on loopback, with the Host header it was made with."""

    def __init__(self, port: int) -> None:
        self._port = port
        self._transport = httpx2.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx2.Request) -> httpx2.Response:
        request.url = request.url.copy_with(scheme="http", host=LOOPBACK_HOST, port=self._port)
        return await self._transport.handle_async_request(request)


@contextmanager
def serving(config: uvicorn.Config, listener: socket.socket) -> Generator[None]:
    """An app served as `config` says on the port `listener` holds, until the block ends."""
    server = SignalingServer(config)
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    try:
        if not server.wait_until_started():
            raise RuntimeError("the server did not start")
        yield
    finally:
        server.should_exit = True
        thread.join(SERVER_STOP_TIMEOUT_SECONDS)


def serving_on_loopback(app: FastAPI, listener: socket.socket) -> AbstractContextManager[None]:
    """`app` served, lifespan included, on the port `listener` holds, until the block ends."""
    return serving(uvicorn.Config(app, log_config=None, proxy_headers=False), listener)
