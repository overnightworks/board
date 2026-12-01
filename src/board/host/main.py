import argparse
from typing import TYPE_CHECKING

import logline
import uvicorn

from board.host.app import create_app
from board.web.page_build import BUILD_DIRECTORY, PageBuild

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from fastapi import FastAPI

LOCAL_HOST = "127.0.0.1"
DEFAULT_PORT = 8000


def serve(app: FastAPI, *, host: str, port: int) -> None:
    uvicorn.run(app, host=host, port=port, log_config=None)


def command_line_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="board", description="Serve the Board page.")
    parser.add_argument("--host", default=LOCAL_HOST, help="the address to listen on")
    parser.add_argument("--port", default=DEFAULT_PORT, type=int, help="the port to listen on")
    return parser


def main(
    arguments: Sequence[str] | None = None,
    *,
    run_server: Callable[..., None] = serve,
    build_directory: Path = BUILD_DIRECTORY,
) -> None:
    options = command_line_parser().parse_args(arguments)
    logline.configure("board")
    run_server(create_app(PageBuild.load(build_directory)), host=options.host, port=options.port)


if __name__ == "__main__":
    main()
