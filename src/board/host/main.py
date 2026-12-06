"""The command line: `board serve` signs people in through the realm's issuer and serves the pages, `/api/account`,
`/health`, `/health/live`, the agents' `/mcp` and, for the realm's people client, the people routes once the database is
at this image's schema; the front follows the Redis `BOARD_REDIS_URL` names, and the start ends where that Redis does
not confirm its subscription. Webauth serves `/auth/start`, `/auth/callback`, `/logout` and `/auth/backchannel-logout`.
`board migrate` brings the database to that schema and reads only the database settings. A start refused for a known
reason ends in one stderr line per refused setting or cause and a nonzero exit."""

import argparse
from functools import partial
from typing import TYPE_CHECKING

import logline
import uvicorn
from webauth.https_client import fetch_provider_metadata_over_https
from webauth.web_auth import IssuerCalls, WebAuthStores

from board.config.secret_files import StartRefusedError
from board.config.settings import (
    DEFAULT_LISTEN_HOST,
    HOST_SETTING,
    read_database_settings,
    read_listen_settings,
    read_serve_settings,
)
from board.host.app import create_app
from board.host.mcp import build_mcp, start_refusal
from board.host.people import build_people
from board.host.session_language import session_account_language
from board.host.session_sweep import SESSION_SWEEP_INTERVAL_SECONDS, sweeping_while_serving
from board.host.sign_in import SignInConfiguration, build_sign_in
from board.store.accounts import LoggingAuditSink
from board.store.cards import keep_card
from board.store.centre import centre_seat_generation
from board.store.people import PostgresPersonHoldings
from board.store.postgres import (
    DatabaseReadiness,
    PostgresSignIn,
    database_engine,
    delete_expired_sessions,
    migrate,
    require_head,
)
from board.store.redis import redis_place_store
from board.web.languages import language_decision
from board.web.pages import BUILD_DIRECTORY, load_pages

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from agents.mcp_server import PlaceStore
    from fastapi import FastAPI
    from webauth.oidc import ProviderMetadataFetch

    from board.config.settings import DatabaseSettings, RedisSettings

SERVE_COMMAND = "serve"
MIGRATE_COMMAND = "migrate"
DEFAULT_PORT = 8080
ISSUER_OVER_HTTPS = IssuerCalls()


def server_config(app: FastAPI, *, host: str, port: int) -> uvicorn.Config:
    # The client address comes from the trusted proxies webauth's front is given, never from uvicorn's own reading.
    return uvicorn.Config(app, host=host, port=port, log_config=None, proxy_headers=False)


def serve(app: FastAPI, *, host: str, port: int) -> None:
    """Runs the server until it ends. Uvicorn exits the process when the app's lifespan fails to start; a start the
    app refused for a known reason ends as that refusal instead, which `main` turns into its one line."""
    try:
        uvicorn.Server(server_config(app, host=host, port=port)).run()
    except SystemExit:
        refusal = start_refusal(app)
        if refusal is None:
            raise
        raise refusal from None


def command_line_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="board", description="Run Board.")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser(
        SERVE_COMMAND, help="serve the page; it refuses a database that is not at this image's schema"
    )
    server.add_argument("--host", help=f"the address to listen on; {HOST_SETTING} sets it, else {DEFAULT_LISTEN_HOST}")
    server.add_argument("--port", default=DEFAULT_PORT, type=int, help="the port to listen on")
    commands.add_parser(MIGRATE_COMMAND, help="bring the database to this image's schema")
    return parser


def serve_on_migrated_database(
    settings: DatabaseSettings,
    sign_in: SignInConfiguration,
    place_store: PlaceStore,
    build_directory: Path,
    *,
    host: str,
    port: int,
    run_server: Callable[..., None],
) -> None:
    """Refuses a page build the shell refuses, a database that is not at this image's head or does not answer, and a
    sign-in that cannot be built; the engine ends with the server, and the sweep of expired sessions with the app. The
    front follows `place_store` from the app's start."""
    with database_engine(settings) as engine:
        transactions = PostgresSignIn(engine, LoggingAuditSink())
        language_of = language_decision(session_account_language(transactions.session_transaction))
        pages = load_pages(build_directory, language_of)
        require_head(engine)
        auth = build_sign_in(
            sign_in,
            pages=pages,
            language_of=language_of,
            stores=WebAuthStores(sign_in=transactions.sign_in_transaction, sessions=transactions.session_transaction),
        )
        mcp = build_mcp(
            sign_in.settings,
            sign_in.realm,
            partial(centre_seat_generation, engine),
            partial(keep_card, engine),
            place_store,
        )
        people = build_people(sign_in.realm, PostgresPersonHoldings(transactions))
        sweep = sweeping_while_serving(partial(delete_expired_sessions, engine), SESSION_SWEEP_INTERVAL_SECONDS)
        run_server(create_app(pages, DatabaseReadiness(engine), auth, mcp, people, sweep), host=host, port=port)


def migrate_database(settings: DatabaseSettings) -> None:
    # A migration, and its wait for another on the advisory lock, run as long as they take.
    with database_engine(settings, statement_timeout=None, lock_timeout=None) as engine:
        migrate(engine)


def main(
    arguments: Sequence[str] | None = None,
    *,
    run_server: Callable[..., None] = serve,
    build_directory: Path = BUILD_DIRECTORY,
    issuer_calls: IssuerCalls = ISSUER_OVER_HTTPS,
    place_store: Callable[[RedisSettings], PlaceStore] = redis_place_store,
    fetch_provider_metadata: ProviderMetadataFetch = fetch_provider_metadata_over_https,
) -> None:
    parser = command_line_parser()
    options = parser.parse_args(arguments)
    logline.configure("board")
    try:
        settings = read_database_settings()
        if options.command == MIGRATE_COMMAND:
            migrate_database(settings)
        else:
            host = options.host or read_listen_settings().host
            serve_settings = read_serve_settings()
            serve_on_migrated_database(
                settings,
                SignInConfiguration(
                    serve_settings.sign_in, serve_settings.realm, issuer_calls, fetch_provider_metadata
                ),
                place_store(serve_settings.redis),
                build_directory,
                host=host,
                port=options.port,
                run_server=run_server,
            )
    except StartRefusedError as refused:
        parser.exit(1, f"{refused}\n")


if __name__ == "__main__":
    main()
