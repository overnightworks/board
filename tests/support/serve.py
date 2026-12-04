"""`board serve` over the environment with its server replaced by a test's body."""

from typing import TYPE_CHECKING, Any

from board.host.main import main
from tests.support.sign_in import issuer_arguments

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from fastapi import FastAPI
    from webauth_testing import FakeIssuer


def serve_and_run(build_directory: Path, issuer: FakeIssuer, body: Callable[[FastAPI], None]) -> None:
    """Runs `board serve` over the environment, which hands its app to `body` instead of listening; the engine and the
    sweep end with `body`."""

    def run_the_app(app: FastAPI, **_options: Any) -> None:
        body(app)

    main(["serve"], run_server=run_the_app, build_directory=build_directory, **issuer_arguments(issuer))
