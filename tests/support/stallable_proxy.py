"""A TCP proxy in front of a server that can stall: after `stall`, bytes stop flowing and new connections are accepted
but never answered, as with a paused container; after `silence_open_connections`, only the connections open by then go
silent while new ones are served; `stall_on` stalls the moment the given bytes pass, which stops a connection between
its login and its query."""

import socket
import threading
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING

from tests.support.loopback import LOOPBACK_HOST

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

CHUNK_BYTES = 65536


class StallableProxy:
    def __init__(self, upstream: tuple[str, int]) -> None:
        self._upstream = upstream
        self._stalled = threading.Event()
        self._stall_marker: bytes | None = None
        self._closed = threading.Event()
        self.connections_accepted = 0
        self._sockets: list[socket.socket] = []
        self._connection_silences: list[threading.Event] = []
        self._listener = socket.create_server((LOOPBACK_HOST, 0))
        self.port = int(self._listener.getsockname()[1])
        self._run(self._accept)

    def stall(self) -> None:
        self._stalled.set()

    def stall_on(self, marker: bytes) -> None:
        self._stall_marker = marker

    def silence_open_connections(self) -> None:
        for silenced in self._connection_silences:
            silenced.set()

    def close(self) -> None:
        self._closed.set()
        for held in [self._listener, *self._sockets]:
            with suppress(OSError):
                # Closing alone leaves a connection open while a pump thread waits in `recv` on it.
                held.shutdown(socket.SHUT_RDWR)
            with suppress(OSError):
                held.close()

    def _run(self, target: Callable[[], None]) -> None:
        threading.Thread(target=target, daemon=True).start()

    def _accept(self) -> None:
        while not self._closed.is_set():
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            self.connections_accepted += 1
            self._sockets.append(client)
            self._run(lambda client=client: self._connect(client))

    def _connect(self, client: socket.socket) -> None:
        if self._stalled.is_set():
            return
        server = socket.create_connection(self._upstream)
        self._sockets.append(server)
        silenced = threading.Event()
        self._connection_silences.append(silenced)
        self._run(lambda: self._pump(client, server, silenced))
        self._pump(server, client, silenced)

    def _pump(self, source: socket.socket, target: socket.socket, silenced: threading.Event) -> None:
        while not self._closed.is_set():
            try:
                data = source.recv(CHUNK_BYTES)
                if not data:
                    return
                if self._stall_marker is not None and self._stall_marker in data:
                    self._stalled.set()
                while (self._stalled.is_set() or silenced.is_set()) and not self._closed.is_set():
                    self._closed.wait(timeout=0.05)
                target.sendall(data)
            except OSError:
                return


@contextmanager
def stallable_proxy(upstream: tuple[str, int]) -> Generator[StallableProxy]:
    proxy = StallableProxy(upstream)
    try:
        yield proxy
    finally:
        proxy.close()
