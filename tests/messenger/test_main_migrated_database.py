"""`board-messenger` as a process against `board serve` over a migrated database, reached through a proxy a test can
cut: it takes the seat a call offers, waits out a refused token and a Board that is gone, ends on a secret the realm
refuses, and puts neither the secret nor a token anywhere."""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pytest
from agents.mcp_wire import MCP_ENDPOINT_PATH
from webauth.ports import AccountKind

from board.config.settings import PUBLIC_ORIGIN_SETTING
from tests.support.calling import OWNER, VIEWER, an_open_call, everyone_agrees, put_in_the_book, the_seats_hold
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket
from tests.support.mcp import AGENT_SUBJECT
from tests.support.messenger import (
    MessengerProcess,
    TokenEndpoint,
    messenger_environment,
    running_messenger,
    token_endpoint,
)
from tests.support.people import seat_account, seed_account
from tests.support.serve import serve_on_loopback
from tests.support.sign_in import new_secret
from tests.support.stallable_proxy import StallableProxy, stallable_proxy
from tests.support.waiting import WAIT_SECONDS

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping
    from pathlib import Path

    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


@dataclass(frozen=True)
class Surroundings:
    """What the messenger's process meets: the realm's token endpoint, the proxy in front of Board and the environment
    that names both."""

    endpoint: TokenEndpoint
    proxy: StallableProxy
    environment: Mapping[str, str]
    directory: Path

    @contextmanager
    def running(self) -> Generator[MessengerProcess]:
        with running_messenger(self.environment, self.directory / "run") as messenger:
            yield messenger


@dataclass(frozen=True)
class Board:
    """`board serve` behind a proxy whose address is its public origin."""

    database: ScratchDatabase
    build_directory: Path
    issuer: FakeIssuer
    directory: Path
    monkeypatch: pytest.MonkeyPatch

    def serve(self, body: Callable[[Surroundings], None]) -> None:
        """Serves Board with a list on which the viewer and the owner said yes while `body` runs."""
        with bound_loopback_socket() as listener:
            origin = f"http://{LOOPBACK_HOST}:{listener.getsockname()[1]}"
            self.monkeypatch.setenv(PUBLIC_ORIGIN_SETTING, origin)

            def behind_the_proxy(port: int) -> None:
                with (
                    token_endpoint(self.issuer, f"{origin}{MCP_ENDPOINT_PATH}", new_secret()) as endpoint,
                    stallable_proxy((LOOPBACK_HOST, port), listener) as proxy,
                ):
                    environment = messenger_environment(origin, endpoint, self.directory)
                    body(Surroundings(endpoint, proxy, environment, self.directory))

            serve_on_loopback(self.build_directory, self.issuer, behind_the_proxy, **everyone_agrees(VIEWER, OWNER))


@pytest.fixture
def board(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Board:
    seed_account(migrated_database, OWNER, sessions=1)
    seed_account(migrated_database, VIEWER, sessions=1)
    # A call or a seat names an account Board admitted earlier.
    seed_account(migrated_database, AGENT_SUBJECT, kind=AccountKind.AGENT)
    return Board(migrated_database, build_directory, issuer, tmp_path, monkeypatch)


def arrived(messenger: MessengerProcess, event: str, count: int = 1) -> None:
    messenger.lines.wait_for(event, logger="board.messenger", count=count, timeout=WAIT_SECONDS)


def told(messenger: MessengerProcess) -> list[tuple[object, object]]:
    """Every line the process wrote to stdout: its event, with whether its seat stood or the code it names."""
    return [(line["event"], line.get("seated", line.get("code"))) for line in messenger.lines.all()]


def assert_nothing_leaked(messenger: MessengerProcess, endpoint: TokenEndpoint, *secrets: str) -> None:
    """Neither a secret nor a granted token, whole or its payload, stands in what the process wrote, and it left no
    file."""
    hidden = [*secrets, *endpoint.granted, *(token.split(".")[1] for token in endpoint.granted)]
    written = messenger.lines.text() + messenger.errors.text()
    assert [value for value in hidden if value in written] == []
    assert messenger.new_files() == []


def test_it_takes_the_seat_an_open_call_offers_with_no_keep_period(board: Board) -> None:
    put_in_the_book(an_open_call(epoch=0))

    def start(surroundings: Surroundings) -> None:
        with surroundings.running() as messenger:
            arrived(messenger, "messenger.seated")
            seat = the_seats_hold()[AGENT_SUBJECT]

        assert surroundings.endpoint.granted
        assert_nothing_leaked(messenger, surroundings.endpoint, surroundings.endpoint.client_secret)
        assert (seat.owner, seat.keep_days) == (OWNER, None)
        assert told(messenger) == [("messenger.started", False), ("messenger.seated", None)]
        assert messenger.errors.text() == ""

    board.serve(start)


def test_it_waits_out_a_refused_token_and_a_board_that_is_cut_off_and_keeps_its_seat(board: Board) -> None:
    seat_account(AGENT_SUBJECT, owner=OWNER)

    def start(surroundings: Surroundings) -> None:
        surroundings.endpoint.claims = {"aud": "https://elsewhere.test/mcp"}
        with surroundings.running() as messenger:
            arrived(messenger, "messenger.waiting")
            surroundings.endpoint.claims = {}
            arrived(messenger, "messenger.resumed")
            surroundings.proxy.cut()
            arrived(messenger, "messenger.waiting", count=2)
            surroundings.proxy.restore()
            arrived(messenger, "messenger.resumed", count=2)

        assert len(surroundings.endpoint.granted) > 1
        assert_nothing_leaked(messenger, surroundings.endpoint, surroundings.endpoint.client_secret)
        assert told(messenger) == [
            ("messenger.waiting", "http_401"),
            ("messenger.started", True),
            ("messenger.resumed", None),
            ("messenger.waiting", "network"),
            ("messenger.resumed", None),
        ]
        assert messenger.errors.text() == ""

    board.serve(start)


def test_a_secret_the_realm_refuses_ends_it_with_one_stderr_line(board: Board) -> None:
    def start(surroundings: Surroundings) -> None:
        held, rotated = surroundings.endpoint.client_secret, new_secret()
        surroundings.endpoint.client_secret = rotated

        with surroundings.running() as messenger:
            status = messenger.exit_status()

        assert_nothing_leaked(messenger, surroundings.endpoint, held, rotated)
        assert status == 1
        [line] = messenger.errors.text().splitlines()
        assert "http_401" in line
        assert told(messenger) == []

    board.serve(start)
