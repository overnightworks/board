"""Board's sign-in over an issuer that runs in the test: the realm, the settings and secret files that name it, and the
app composed from them over webauth's single-process stores."""

import secrets
from contextlib import asynccontextmanager, nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from agents.mcp_server import InMemoryPlaceStore, PlaceStoreError
from fastapi.testclient import TestClient
from webauth.single_process_stores import SingleProcessStores
from webauth.web_auth import IssuerCalls, WebAuthStores
from webauth_testing import FakeIssuer

from board.config.settings import read_realm_settings, read_sign_in_settings
from board.host.app import create_app
from board.host.mcp import build_mcp
from board.host.sign_in import SIGN_IN_PATHS, SignInConfiguration, build_sign_in
from board.store.accounts import LoggingAuditSink
from board.web.languages import language_decision
from board.web.pages import load_pages
from tests.support.readiness import the_database_answers

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
    from datetime import timedelta
    from pathlib import Path

    from agents.mcp_server import PlaceStore
    from agents.mcp_server.place_store import ListeningTurn, PlaceSignal
    from fastapi import FastAPI
    from webauth.config import WebAuthConfig

    from board.config.settings import RedisSettings
    from board.web.languages import LanguageOf

REALM_PATH = "/realms/board"
ISSUER_URL = f"https://issuer.example{REALM_PATH}"
CLIENT_ID = "board"
LOGIN_GROUP = "/apps/board"
ADMIN_GROUP = "/apps/board/admin"
MCP_GROUP = "/apps/board/mcp"
AGENT_GROUP = "/agents"
MCP_SCOPE = "board:mcp"
MCP_CLIENT_ID = "board-mcp"
PUBLIC_ORIGIN = "https://board.test"
LOCAL_ORIGIN = "http://127.0.0.1:8000"
# What the refusal tests put where a password or a secret value would stand; no line may repeat it.
SENTINEL = "sentinel-value"
REDIS_URL = "redis://redis.test:6379/0"
# The pod network, whose proxy names the client.
TRUSTED_PROXIES = "10.42.0.0/16"


def fake_issuer(client_secret: str, issuer_url: str = ISSUER_URL) -> FakeIssuer:
    return FakeIssuer(issuer=issuer_url, client_id=CLIENT_ID, client_secret=client_secret)


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def serve_environment(
    directory: Path, client_secret: str, public_origin: str = PUBLIC_ORIGIN, issuer_url: str = ISSUER_URL
) -> dict[str, str]:
    """The environment `board serve` reads beyond the database, with the two secrets in files of `directory`."""
    session_secret_file = directory / "session-secret"
    session_secret_file.write_text(new_secret() + "\n")
    client_secret_file = directory / "oidc-client-secret"
    client_secret_file.write_text(client_secret + "\n")
    return {
        "BOARD_OIDC_ISSUER": issuer_url,
        "BOARD_PUBLIC_ORIGIN": public_origin,
        "BOARD_TRUSTED_PROXIES": TRUSTED_PROXIES,
        "BOARD_SESSION_SECRET_FILE": str(session_secret_file),
        "BOARD_OIDC_CLIENT_SECRET_FILE": str(client_secret_file),
        "BOARD_REDIS_URL": REDIS_URL,
        "REALM_CLIENT_ID": CLIENT_ID,
        "REALM_LOGIN_GROUP": LOGIN_GROUP,
        "REALM_ADMIN_GROUP": ADMIN_GROUP,
        "REALM_MCP_GROUP": MCP_GROUP,
        "REALM_MCP_SCOPE": MCP_SCOPE,
        "REALM_AGENT_GROUP": AGENT_GROUP,
        "REALM_MCP_CLIENT_ID": MCP_CLIENT_ID,
    }


def in_memory_place_store(_settings: RedisSettings) -> PlaceStore:
    """The place store of tests that need no Redis."""
    return InMemoryPlaceStore()


class RefusingPlaceStore(InMemoryPlaceStore):
    """A place store that refuses every subscription at once."""

    @asynccontextmanager
    async def following(
        self,
        *,
        on_resync: Callable[[], None],
        on_signal: Callable[[PlaceSignal | ListeningTurn], None],
        on_failed: Callable[[Exception], None],
        ready_within: timedelta,
    ) -> AsyncGenerator[None]:
        raise PlaceStoreError("refused")
        yield


def refusing_place_store(_settings: RedisSettings) -> PlaceStore:
    """The place store of tests whose start the Redis refuses."""
    return RefusingPlaceStore()


def issuer_arguments(issuer: FakeIssuer) -> dict[str, Any]:
    """The two calls `main` makes to the issuer, answered by `issuer`."""
    return {
        "issuer_calls": IssuerCalls(post_token_request=issuer.post_token_request, fetch_key_set=issuer.fetch_key_set),
        "fetch_provider_metadata": issuer.fetch_provider_metadata,
    }


def outside_arguments(issuer: FakeIssuer) -> dict[str, Any]:
    """What `main` takes from outside the process: its calls to the issuer and a place store that keeps its state in
    the process."""
    return {**issuer_arguments(issuer), "place_store": in_memory_place_store}


def sign_in_configuration(issuer: FakeIssuer) -> SignInConfiguration:
    """The configuration the environment names, its calls to the issuer answered by `issuer`."""
    return SignInConfiguration(read_sign_in_settings(), read_realm_settings(), **issuer_arguments(issuer))


@dataclass(frozen=True)
class SignedOutApp:
    """The composed app, with the config its session cookies are made under."""

    app: FastAPI
    config: WebAuthConfig

    def client(self, *, raise_server_exceptions: bool = True) -> TestClient:
        # The cookies are `Secure`, so the client talks to the public origin's https address.
        return TestClient(
            self.app,
            base_url=PUBLIC_ORIGIN,
            follow_redirects=False,
            raise_server_exceptions=raise_server_exceptions,
        )


# The language decision of a Board whose requests name no account language.
language_of_the_browser = language_decision(lambda _request: None)


def single_process_stores() -> WebAuthStores:
    stores = SingleProcessStores(audit=LoggingAuditSink())
    return WebAuthStores(sign_in=stores.transaction, sessions=lambda: nullcontext(stores.sessions))


def no_seat(_account_id: str) -> None:
    return None


def keeps_no_card(**_card: object) -> bool:
    return False


def composed_app(
    build_directory: Path,
    issuer: FakeIssuer,
    database_answers: Callable[[], Awaitable[bool]] = the_database_answers,
    language_of: LanguageOf = language_of_the_browser,
    place_store: PlaceStore | None = None,
) -> SignedOutApp:
    place_store = InMemoryPlaceStore() if place_store is None else place_store
    pages = load_pages(build_directory, language_of)
    configuration = sign_in_configuration(issuer)
    auth = build_sign_in(configuration, pages=pages, language_of=language_of, stores=single_process_stores())
    mcp = build_mcp(configuration.settings, configuration.realm, no_seat, keeps_no_card, place_store)
    return SignedOutApp(create_app(pages, database_answers, auth, mcp, None), auth.config)


def member_claims(*, groups: tuple[str, ...] = (LOGIN_GROUP,), username: str = "anna") -> Mapping[str, object]:
    return {"groups": list(groups), "preferred_username": username}


def sign_in(client: TestClient, issuer: FakeIssuer, subject: str, claims: Mapping[str, object]) -> None:
    """Walks the browser's way through the issuer for `subject`: the start route, the issuer's answer, the callback."""
    authorization_url = client.get(SIGN_IN_PATHS.start).headers["location"]
    callback_query = issuer.authorize(authorization_url, subject=subject, claims=claims)
    client.get(f"{SIGN_IN_PATHS.callback}?{callback_query}")
