"""Board served for a browser: composed as `board serve` composes it, in this process over a database that
`board migrate` brought to head, with a fake issuer in place of the realm."""

import threading
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

import pytest
from webauth.config import installed_web_auth_config

from board.config.settings import setting_name
from board.host.main import ListensEndingServer, main, server_config
from board.host.mcp import end_listens
from tests.support.issuer_in_browser import PersonAtTheIssuer, RunningBoard, issuer_pages, serving_over_https
from tests.support.loopback import (
    LOOPBACK_HOST,
    SERVER_START_DEADLINE_SECONDS,
    SERVER_STOP_TIMEOUT_SECONDS,
    SignalingServer,
    bound_loopback_socket,
)
from tests.support.sign_in import REALM_PATH, fake_issuer, new_secret, outside_arguments, serve_environment

if TYPE_CHECKING:
    import socket
    from collections.abc import Callable, Generator, Mapping
    from pathlib import Path

    import uvicorn
    from fastapi import FastAPI
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase


class SignalingBoardServer(ListensEndingServer, SignalingServer):
    """Board's server, stopping as `board serve` stops, which also says when it listens."""

    def __init__(self, config: uvicorn.Config, end_listens: Callable[[], None], settled: threading.Event) -> None:
        super().__init__(config, end_listens)
        self.settled = settled


class ServerThread(threading.Thread):
    """`main(["serve"])` on a thread of its own, with a server that records the app and stops when asked."""

    def __init__(self, listener: socket.socket, issuer: FakeIssuer, outside: Mapping[str, Any]) -> None:
        super().__init__(daemon=True)
        self._listener = listener
        self._issuer = issuer
        self._outside = outside
        self.app: FastAPI | None = None
        self.server: SignalingServer | None = None
        self.settled = threading.Event()
        self.failure: BaseException | None = None

    def run(self) -> None:
        port = self._listener.getsockname()[1]
        try:
            main(
                ["serve", "--host", LOOPBACK_HOST, "--port", str(port)],
                run_server=self._run_server,
                **outside_arguments(self._issuer, **self._outside),
            )
        except BaseException as failure:
            self.failure = failure
        finally:
            self.settled.set()

    def _run_server(self, app: FastAPI, *, host: str, port: int) -> None:
        self.app = app
        config = server_config(app, host=host, port=port)
        self.server = SignalingBoardServer(config, partial(end_listens, app), self.settled)
        self.server.run(sockets=[self._listener])

    def stop(self) -> None:
        if self.server is not None:
            self.server.should_exit = True
        self.join(timeout=SERVER_STOP_TIMEOUT_SECONDS)


def wait_until_served(thread: ServerThread) -> None:
    thread.settled.wait(SERVER_START_DEADLINE_SECONDS)
    if thread.server is None or not thread.server.started:
        pytest.fail(f"board serve did not serve within {SERVER_START_DEADLINE_SECONDS} seconds: {thread.failure!r}")


def started_board(
    environment: Mapping[str, str], listener: socket.socket, issuer: FakeIssuer, outside: Mapping[str, Any]
) -> ServerThread:
    """`board migrate` and `board serve` over `environment`, which they read only while they compose the app: it stays
    set for no longer."""
    with pytest.MonkeyPatch.context() as patched:
        for name, value in environment.items():
            patched.setenv(name, value)
        main(["migrate"])
        thread = ServerThread(listener, issuer, outside)
        thread.start()
        try:
            wait_until_served(thread)
        except BaseException:
            thread.stop()
            raise
    return thread


@contextmanager
def serving_board(database: ScratchDatabase, directory: Path, **outside: Any) -> Generator[RunningBoard]:
    """Board serving `database` on a free loopback port while the block runs, its page built by `make frontend`, the
    issuer's browser-facing pages over https on a port of their own. It trusts loopback as its front, so each context
    names its own client address and holds its own sign-in budget. `outside` replaces what `main` takes from outside
    the process.

    The origin is `http://localhost:<port>`: Chromium treats it as secure, so the session cookie keeps its `Secure`
    attribute without a certificate.
    """
    with bound_loopback_socket() as listener, bound_loopback_socket() as issuer_listener:
        port, issuer_port = listener.getsockname()[1], issuer_listener.getsockname()[1]
        origin = f"http://localhost:{port}"
        issuer_url = f"https://localhost:{issuer_port}{REALM_PATH}"
        client_secret = new_secret()
        issuer = fake_issuer(client_secret, issuer_url)
        person = PersonAtTheIssuer(subject="no-one-yet")
        with serving_over_https(issuer_pages(issuer, issuer_url, origin, person), issuer_listener, directory):
            environment = {
                **database.environment,
                **serve_environment(directory, client_secret, origin, issuer_url),
                setting_name("trusted_proxies"): LOOPBACK_HOST,
            }
            thread = started_board(environment, listener, issuer, outside)
            try:
                assert thread.app is not None
                session_cookie_name = installed_web_auth_config(thread.app).session_cookie_name
                yield RunningBoard(origin, issuer_url, issuer, person, session_cookie_name)
            finally:
                thread.stop()
    assert thread.failure is None or (isinstance(thread.failure, SystemExit) and thread.failure.code in (None, 0))
