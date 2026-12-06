"""`board serve` over the environment with its server replaced by a test's body."""

from typing import TYPE_CHECKING, Any

from board.host.main import main
from tests.support.loopback import bound_loopback_socket, serving_on_loopback
from tests.support.sign_in import outside_arguments

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastapi import FastAPI
    from webauth_testing import FakeIssuer


def serve_and_run(build_directory: Path, issuer: FakeIssuer, body: Callable[[FastAPI], None], **outside: Any) -> None:
    """Runs `board serve` over the environment, which hands its app to `body` instead of listening; the engine and the
    sweep end with `body`. `outside` replaces what `main` takes from outside the process."""

    def run_the_app(app: FastAPI, **_options: Any) -> None:
        body(app)

    main(
        ["serve"],
        run_server=run_the_app,
        build_directory=build_directory,
        **{**outside_arguments(issuer), **outside},
    )


def serve_on_loopback(build_directory: Path, issuer: FakeIssuer, body: Callable[[int], None], **outside: Any) -> None:
    """`board serve` over the environment, its app on a loopback port while `body` runs with the port."""

    def run_on_loopback(app: FastAPI) -> None:
        with bound_loopback_socket() as listener, serving_on_loopback(app, listener):
            body(listener.getsockname()[1])

    serve_and_run(build_directory, issuer, run_on_loopback, **outside)
