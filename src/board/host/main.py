"""The command line: `board serve` serves the page and `/health` once the database is at this image's schema, and
`board migrate` brings the database to that schema and reads only the database settings. A start refused for a known
reason ends in one stderr line per refused setting or cause and a nonzero exit."""

import argparse
from contextlib import closing
from typing import TYPE_CHECKING

import logline
import uvicorn

from board.config.secret_files import StartRefusedError
from board.config.settings import read_database_settings
from board.host.app import create_app
from board.store.postgres import DatabaseReadiness, database_engine, migrate, require_head
from board.web.page_build import BUILD_DIRECTORY, PageBuild

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from fastapi import FastAPI

    from board.config.settings import DatabaseSettings

SERVE_COMMAND = "serve"
MIGRATE_COMMAND = "migrate"
DEFAULT_HOST = "0.0.0.0"  # noqa: S104 - the pod listens on every interface so the platform's probes reach it
DEFAULT_PORT = 8080


def serve(app: FastAPI, *, host: str, port: int) -> None:
    uvicorn.run(app, host=host, port=port, log_config=None)


def command_line_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="board", description="Run Board.")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser(
        SERVE_COMMAND, help="serve the page; it refuses a database that is not at this image's schema"
    )
    server.add_argument("--host", default=DEFAULT_HOST, help="the address to listen on")
    server.add_argument("--port", default=DEFAULT_PORT, type=int, help="the port to listen on")
    commands.add_parser(MIGRATE_COMMAND, help="bring the database to this image's schema")
    return parser


def serve_on_migrated_database(
    settings: DatabaseSettings,
    page_build: PageBuild,
    *,
    host: str,
    port: int,
    run_server: Callable[..., None],
) -> None:
    """Refuses a database that is not at this image's head or does not answer; the engine ends with the server."""
    with database_engine(settings) as engine:
        require_head(engine)
        with closing(DatabaseReadiness(engine)) as database_answers:
            run_server(create_app(page_build, database_answers), host=host, port=port)


def migrate_database(settings: DatabaseSettings) -> None:
    with database_engine(settings) as engine:
        migrate(engine)


def main(
    arguments: Sequence[str] | None = None,
    *,
    run_server: Callable[..., None] = serve,
    build_directory: Path = BUILD_DIRECTORY,
) -> None:
    parser = command_line_parser()
    options = parser.parse_args(arguments)
    logline.configure("board")
    try:
        settings = read_database_settings()
        if options.command == MIGRATE_COMMAND:
            migrate_database(settings)
        else:
            serve_on_migrated_database(
                settings,
                PageBuild.load(build_directory),
                host=options.host,
                port=options.port,
                run_server=run_server,
            )
    except StartRefusedError as refused:
        parser.exit(1, f"{refused}\n")


if __name__ == "__main__":
    main()
