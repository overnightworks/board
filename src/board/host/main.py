"""The command line: `board serve` signs people in through the realm's issuer and serves the pages, `/api/account`,
`/api/centre/agents` with its call and its send-away, `/health`, `/health/live`, the agents' `/mcp` and, for the realm's
people client, the people routes once this image may run on the database's schema; the front follows the Redis
`BOARD_REDIS_URL` names, and the start ends where that Redis does not confirm its subscription. It judges who shares
places with agents on the list platform serves at `BOARD_SHARING_LIST_URL`. Webauth serves
`/auth/start`, `/auth/callback`, `/logout`, `/auth/backchannel-logout` and the gated session probe `GET /auth/session`.
`board migrate` brings the database to this image's schema, or leaves one a newer image migrated as it is where this
image may run on it, and reads only the database settings. A start refused for a known reason ends in one stderr line
per refused setting or cause and a nonzero exit."""

import argparse
from functools import partial
from typing import TYPE_CHECKING

import logline
import uvicorn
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
from board.host.mcp import end_listens, start_refusal
from board.host.sharing_list import served_sharing_list
from board.host.sign_in import SignInConfiguration
from board.store.accounts import LoggingAuditSink
from board.store.cards import cards_listed_to, keep_card, keep_report, reports_listed_to
from board.store.centre import accounts_with_a_live_session, open_centre_book
from board.store.object_store import s3_object_store
from board.store.people import PostgresPersonHoldings
from board.store.postgres import (
    DatabaseReadiness,
    PostgresSignIn,
    database_engine,
    delete_expired_sessions,
    migrate,
    require_schema,
)
from board.store.redis import redis_place_store
from board.web.pages import BUILD_DIRECTORY

if TYPE_CHECKING:
    import socket
    from collections.abc import Callable, Sequence
    from datetime import datetime
    from pathlib import Path

    from agents.mcp_server import AgentPlaceStore
    from fastapi import FastAPI
    from sqlalchemy import Engine

    from board.config.settings import DatabaseSettings, ObjectStoreSettings, RedisSettings
    from board.host.sharing_list import CentreSharingList, SharingListSource
    from board.store.object_store import ObjectStore

SERVE_COMMAND = "serve"
MIGRATE_COMMAND = "migrate"
DEFAULT_PORT = 8080
ISSUER_OVER_HTTPS = IssuerCalls()


def server_config(app: FastAPI, *, host: str, port: int) -> uvicorn.Config:
    # The client address comes from the trusted proxies webauth's front is given, never from uvicorn's own reading.
    return uvicorn.Config(app, host=host, port=port, log_config=None, proxy_headers=False)


class ListensEndingServer(uvicorn.Server):
    """uvicorn's server that ends every open listen as its stop begins, right before it closes its port. uvicorn waits
    for every open connection before it runs the app's own shutdown, and a listen stays open until its time limit."""

    def __init__(self, config: uvicorn.Config, end_listens: Callable[[], None]) -> None:
        super().__init__(config)
        self._end_listens = end_listens

    async def shutdown(self, sockets: list[socket.socket] | None = None) -> None:
        self._end_listens()
        await super().shutdown(sockets=sockets)


def serve(app: FastAPI, *, host: str, port: int) -> None:
    """Runs the server until it ends. Uvicorn exits the process when the app's lifespan fails to start; a start the
    app refused for a known reason ends as that refusal instead, which `main` turns into its one line."""
    try:
        ListensEndingServer(server_config(app, host=host, port=port), partial(end_listens, app)).run()
    except SystemExit:
        refusal = start_refusal(app)
        if refusal is None:
            raise
        raise refusal from None


def command_line_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="board", description="Run Board.")
    commands = parser.add_subparsers(dest="command", required=True)
    server = commands.add_parser(
        SERVE_COMMAND, help="serve the page; it refuses a database whose schema this image may not run on"
    )
    server.add_argument("--host", help=f"the address to listen on; {HOST_SETTING} sets it, else {DEFAULT_LISTEN_HOST}")
    server.add_argument("--port", default=DEFAULT_PORT, type=int, help="the port to listen on")
    commands.add_parser(
        MIGRATE_COMMAND, help="bring the database to this image's schema, or leave a newer one it may run on"
    )
    return parser


def _outside_stores(
    engine: Engine,
    place_store: AgentPlaceStore,
    object_store: ObjectStore,
    sharing_list: Callable[[Callable[[], datetime]], CentreSharingList],
) -> AppStores:
    """What the app keeps outside the process: Postgres through `engine`, the place store, the bucket of people's files
    and, built on the app's clock, the source of who shares places with agents."""
    transactions = PostgresSignIn(engine, LoggingAuditSink())
    return AppStores(
        require_schema=partial(require_schema, engine),
        web_auth=WebAuthStores(sign_in=transactions.sign_in_transaction, sessions=transactions.session_transaction),
        database_answers=DatabaseReadiness(engine),
        keep_card=partial(keep_card, engine),
        keep_report=partial(keep_report, engine),
        cards_listed_to=partial(cards_listed_to, engine),
        reports_listed_to=partial(reports_listed_to, engine),
        person_holdings=partial(PostgresPersonHoldings, transactions, object_store),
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
    object_store: ObjectStore,
    sharing_list: Callable[[Callable[[], datetime]], CentreSharingList],
    build_directory: Path,
    *,
    host: str,
    port: int,
    run_server: Callable[..., None],
) -> None:
    """Refuses a page build the shell refuses, a database this image may not run on or that does not answer, and a
    sign-in that cannot be built; the engine ends with the server, and the sweep of expired sessions with the app. The
    front follows `place_store` from the app's start, and a person's call is judged on the list of the source that
    `sharing_list` builds."""
    with database_engine(settings) as engine:
        stores = _outside_stores(engine, place_store, object_store, sharing_list)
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
    object_store: Callable[[ObjectStoreSettings], ObjectStore] = s3_object_store,
    sharing_list: SharingListSource = served_sharing_list,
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
                SignInConfiguration(serve_settings.sign_in, serve_settings.realm, issuer_calls),
                place_store(serve_settings.redis),
                object_store(serve_settings.object_store),
                partial(sharing_list, serve_settings.sharing_list.sharing_list_url, serve_settings.sign_in.oidc_issuer),
                build_directory,
                host=host,
                port=options.port,
                run_server=run_server,
            )
    except StartRefusedError as refused:
        parser.exit(1, f"{refused}\n")


if __name__ == "__main__":
    main()
