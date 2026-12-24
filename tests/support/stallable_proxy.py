"""A TCP proxy in front of a server that can stall: after `stall`, bytes stop flowing and new connections are accepted
but never answered, as with a paused container; after `silence_open_connections`, only the connections open by then go
silent while new ones are served; `stall_on` stalls the moment the given bytes pass, which stops a connection between
its login and its query; `cut` closes every connection, and each new one until `restore`, as a server that went away
does."""

import socket
import threading
from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING

from tests.support.loopback import LOOPBACK_HOST

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

CHUNK_BYTES = 65536


def _close(held: socket.socket) -> None:
    with suppress(OSError):
        # Closing alone leaves a connection open while a pump thread waits in `recv` on it.
        held.shutdown(socket.SHUT_RDWR)
    with suppress(OSError):
        held.close()


class StallableProxy:
    """The proxy in front of `upstream`; it listens on `listener`, a bound socket whose port the caller knows before
    the upstream exists, or on a free port of its own."""

    def __init__(self, upstream: tuple[str, int], listener: socket.socket | None = None) -> None:
        self._upstream = upstream
        self._stalled = threading.Event()
        self._stall_marker: bytes | None = None
        self._closed = threading.Event()
        self.connections_accepted = 0
        self._sockets: list[socket.socket] = []
        self._connection_silences: list[threading.Event] = []
        self._cut = False
        self._cutting = threading.Lock()
        if listener is None:
            listener = socket.create_server((LOOPBACK_HOST, 0))
        else:
            listener.listen()
        self._listener = listener
        self.port = int(self._listener.getsockname()[1])
        self._run(self._accept)

    def stall(self) -> None:
        self._stalled.set()

    def stall_on(self, marker: bytes) -> None:
        self._stall_marker = marker

    def silence_open_connections(self) -> None:
        for silenced in self._connection_silences:
            silenced.set()

    def cut(self) -> None:
        with self._cutting:
            self._cut = True
            for held in self._sockets:
                _close(held)

    def restore(self) -> None:
        with self._cutting:
            self._cut = False

    def close(self) -> None:
        self._closed.set()
        for held in [self._listener, *self._sockets]:
            _close(held)

    def _keep(self, opened: socket.socket) -> None:
        """Holds `opened` for `cut` and `close`; while the proxy is cut it is closed at once."""
        with self._cutting:
            self._sockets.append(opened)
            if self._cut:
                _close(opened)

    def _run(self, target: Callable[[], None]) -> None:
        threading.Thread(target=target, daemon=True).start()

    def _accept(self) -> None:
        while not self._closed.is_set():
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            self.connections_accepted += 1
            self._keep(client)
            self._run(lambda client=client: self._connect(client))

    def _connect(self, client: socket.socket) -> None:
        if self._stalled.is_set():
            return
        server = socket.create_connection(self._upstream)
        self._keep(server)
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
def stallable_proxy(upstream: tuple[str, int], listener: socket.socket | None = None) -> Generator[StallableProxy]:
    proxy = StallableProxy(upstream, listener)
    try:
        yield proxy
    finally:
        proxy.close()
