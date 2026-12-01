"""The loopback address tests listen on or point at."""

import socket

LOOPBACK_HOST = "127.0.0.1"


def free_port() -> int:
    """A port nobody listens on, free at the time of the call."""
    with socket.socket() as probe:
        probe.bind((LOOPBACK_HOST, 0))
        return int(probe.getsockname()[1])
