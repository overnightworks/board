from typing import TYPE_CHECKING, Any

import logline.testing
import pytest
from fastapi import FastAPI

from board.host.main import DEFAULT_PORT, LOCAL_HOST, main
from board.web.page_build import PageBuildMissingError

if TYPE_CHECKING:
    from pathlib import Path


class ServerRecord:
    """A server that does not run: it keeps what the command handed it."""

    def __init__(self) -> None:
        self.app: FastAPI | None = None
        self.options: dict[str, Any] = {}

    def __call__(self, app: FastAPI, **options: Any) -> None:
        self.app = app
        self.options = options


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        pytest.param([], {"host": LOCAL_HOST, "port": DEFAULT_PORT}, id="local-by-default"),
        pytest.param(["--host", "192.0.2.1", "--port", "9000"], {"host": "192.0.2.1", "port": 9000}, id="as-asked"),
    ],
)
def test_the_command_serves_the_page_where_it_is_asked_to(
    build_directory: Path, arguments: list[str], expected: dict[str, Any]
) -> None:
    server = ServerRecord()

    with logline.testing.configured("board"):
        main(arguments, run_server=server, build_directory=build_directory)

    assert server.options == expected
    assert isinstance(server.app, FastAPI)


def test_the_command_refuses_to_start_without_a_page_build(tmp_path: Path) -> None:
    server = ServerRecord()

    with pytest.raises(PageBuildMissingError), logline.testing.configured("board"):
        main([], run_server=server, build_directory=tmp_path)
