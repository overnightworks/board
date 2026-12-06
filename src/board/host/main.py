"""The command line: `board serve` signs people in through the realm's issuer and serves the pages, `/api/account`,
`/api/centre/agents` with its call, `/health`, `/health/live`, the agents' `/mcp` and, for the realm's people client,
the people routes once the database is at this image's schema; the front follows the Redis `BOARD_REDIS_URL` names, and
the start ends where that Redis does not confirm its subscription. Webauth serves `/auth/start`, `/auth/callback`,
`/logout`, `/auth/backchannel-logout` and the gated session probe `GET /auth/session`. `board migrate` brings the
database to that schema and reads only the database settings. A start refused for a known reason ends in one stderr
line per refused setting or cause and a nonzero exit."""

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
from board.host.app import AppStores, create_app
from board.host.mcp import start_refusal
from board.host.sign_in import SignInConfiguration
from board.store.accounts import LoggingAuditSink
from board.store.cards import keep_card
from board.store.centre import accounts_with_a_live_session, centre_seat_generation, open_centre_book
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
from board.web.calling import no_sharing_list
from board.web.pages import BUILD_DIRECTORY

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from agents.mcp_server import AgentPlaceStore
    from agents.sharing import SharingList
    from fastapi import FastAPI
    from sqlalchemy import Engine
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


def _outside_stores(
    engine: Engine, place_store: AgentPlaceStore, sharing_list: Callable[[], SharingList | None]
) -> AppStores:
    """What the app keeps outside the process: Postgres through `engine`, the place store and the list of who shares
    places with agents."""
    transactions = PostgresSignIn(engine, LoggingAuditSink())
    return AppStores(
        require_schema=partial(require_head, engine),
        web_auth=WebAuthStores(sign_in=transactions.sign_in_transaction, sessions=transactions.session_transaction),
        database_answers=DatabaseReadiness(engine),
        seat_generation=partial(centre_seat_generation, engine),
        keep_card=partial(keep_card, engine),
        person_holdings=PostgresPersonHoldings(transactions),
        sweep_sessions=partial(delete_expired_sessions, engine),
        places=place_store,
        live_accounts=partial(accounts_with_a_live_session, engine),
        sharing_list=sharing_list,
        open_centre_book=partial(open_centre_book, engine),
    )


def serve_on_migrated_database(
    settings: DatabaseSettings,
    sign_in: SignInConfiguration,
    place_store: AgentPlaceStore,
    sharing_list: Callable[[], SharingList | None],
    build_directory: Path,
    *,
    host: str,
    port: int,
    run_server: Callable[..., None],
) -> None:
    """Refuses a page build the shell refuses, a database that is not at this image's head or does not answer, and a
    sign-in that cannot be built; the engine ends with the server, and the sweep of expired sessions with the app. The
    front follows `place_store` from the app's start, and a person's call is judged on `sharing_list`."""
    with database_engine(settings) as engine:
        stores = _outside_stores(engine, place_store, sharing_list)
        run_server(create_app(sign_in, build_directory, stores), host=host, port=port)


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
    place_store: Callable[[RedisSettings], AgentPlaceStore] = redis_place_store,
    sharing_list: Callable[[], SharingList | None] = no_sharing_list,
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
                sharing_list,
                build_directory,
                host=host,
                port=options.port,
                run_server=run_server,
            )
    except StartRefusedError as refused:
        parser.exit(1, f"{refused}\n")


if __name__ == "__main__":
    main()
