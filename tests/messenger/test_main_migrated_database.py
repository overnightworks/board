"""`board-messenger` as a process against `board serve` over a migrated database, reached through a proxy a test can
cut, with a stand-in for `aco` first on its PATH: it takes the seat a call offers, waits out a refused token and a Board
that is gone, has its owner's waiting card kept by its first sweep, takes a seat while a sweep hangs, ends on a secret
the realm refuses and on a failure no wait mends inside a sweep, and writes no secret, token or word of a card."""

from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

import pytest
from agents.mcp_wire import MCP_ENDPOINT_PATH
from webauth.ports import AccountKind

from board.config.settings import PUBLIC_ORIGIN_SETTING
from board.tool_contract import CARD_HASH_DIFFERS
from board.web.calling import CENTRE_AGENT_CALL_PATH, CENTRE_AGENT_SEND_AWAY_PATH, CENTRE_AGENTS_PATH
from board.web.commands import STEPS_PATH
from tests.support.aco_stand_in import aco_stand_in, inbox_answer, item_row, repository_read, step_row
from tests.support.calling import (
    OWNER,
    SAME_ORIGIN,
    VIEWER,
    an_open_call,
    everyone_agrees,
    put_in_the_book,
    signed_in,
    the_seats_hold,
)
from tests.support.card import card_line, card_line_of_a_newer_aco
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket
from tests.support.mcp import AGENT_SUBJECT
from tests.support.messenger import (
    MessengerProcess,
    TokenEndpoint,
    arrived,
    messenger_environment,
    running_messenger,
    sweep_stops,
    token_endpoint,
    told,
)
from tests.support.people import reports_held, seat_account, seed_account
from tests.support.serve import serve_on_loopback
from tests.support.sign_in import LOGIN_GROUP, new_secret
from tests.support.stallable_proxy import StallableProxy, stallable_proxy
from tests.support.waiting import wait_for

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping
    from pathlib import Path

    from logline.testing import LogStream
    from pydantic import JsonValue
    from webauth.testing import FakeIssuer

    from tests.support.aco_stand_in import AcoStandIn
    from tests.support.scratch_database import ScratchDatabase

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]

# The lines of the sweep, which runs beside the seat loop, so that their place among its lines is chance.
SWEEP_EVENTS = frozenset(
    {"messenger.sweep_stopped", "messenger.card_not_kept", "messenger.step_not_kept", "messenger.reported"}
)


@dataclass(frozen=True)
class Surroundings:
    """What the messenger's process meets: the realm's token endpoint, the proxy in front of Board, the `aco` of its
    PATH and the environment that names them, and the port Board itself listens on."""

    endpoint: TokenEndpoint
    proxy: StallableProxy
    environment: Mapping[str, str]
    directory: Path
    aco: AcoStandIn
    port: int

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
                    aco = aco_stand_in(self.directory / "bin")
                    environment = messenger_environment(origin, endpoint, self.directory)
                    environment["PATH"] = str(aco.directory)
                    body(Surroundings(endpoint, proxy, environment, self.directory, aco, port))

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


def assert_nothing_leaked(messenger: MessengerProcess, endpoint: TokenEndpoint, *secrets: str) -> None:
    """Neither a secret nor a granted token, whole or its payload, stands in what the process wrote, and it left no
    file."""
    hidden = [*secrets, *endpoint.granted, *(token.split(".")[1] for token in endpoint.granted)]
    written = messenger.lines.text() + messenger.errors.text()
    assert [value for value in hidden if value in written] == []
    assert messenger.new_files() == []


def seat_told(lines: LogStream) -> list[tuple[object, object]]:
    return [(event, told_with) for event, told_with in told(lines) if event not in SWEEP_EVENTS]


def words_of(value: JsonValue) -> list[str]:
    """Every free text a card line holds, which is what of it could be told apart in the output."""
    match value:
        case str():
            return [value] if " " in value else []
        case dict():
            return [word for each in value.values() for word in words_of(each)]
        case list():
            return [word for each in value for word in words_of(each)]
        case _:
            return []


def test_it_takes_the_seat_an_open_call_offers_with_no_keep_period(board: Board) -> None:
    put_in_the_book(an_open_call(epoch=0))

    def start(surroundings: Surroundings) -> None:
        with surroundings.running() as messenger:
            arrived(messenger.lines, "messenger.seated")
            seat = the_seats_hold()[AGENT_SUBJECT]

        assert surroundings.endpoint.granted
        assert_nothing_leaked(messenger, surroundings.endpoint, surroundings.endpoint.client_secret)
        assert (seat.owner, seat.keep_days) == (OWNER, None)
        assert seat_told(messenger.lines) == [("messenger.started", False), ("messenger.seated", None)]
        assert messenger.errors.text() == ""

    board.serve(start)


def test_it_waits_out_a_refused_token_and_a_board_that_is_cut_off_and_keeps_its_seat(board: Board) -> None:
    seat_account(AGENT_SUBJECT, owner=OWNER)

    def start(surroundings: Surroundings) -> None:
        surroundings.endpoint.claims = {"aud": "https://elsewhere.test/mcp"}
        with surroundings.running() as messenger:
            arrived(messenger.lines, "messenger.waiting")
            surroundings.endpoint.claims = {}
            arrived(messenger.lines, "messenger.resumed")
            surroundings.proxy.cut()
            arrived(messenger.lines, "messenger.waiting", count=2)
            surroundings.proxy.restore()
            arrived(messenger.lines, "messenger.resumed", count=2)

        assert len(surroundings.endpoint.granted) > 1
        assert_nothing_leaked(messenger, surroundings.endpoint, surroundings.endpoint.client_secret)
        assert seat_told(messenger.lines) == [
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
        assert told(messenger.lines) == []

    board.serve(start)


def test_its_first_sweep_keeps_card_and_step_for_the_owner_and_writes_no_word_of_them(board: Board) -> None:
    seat_account(AGENT_SUBJECT, owner=OWNER)
    rows = (item_row(7, card_line()), item_row(8, card_line_of_a_newer_aco()))
    inbox = inbox_answer(repository_read("owner/a", *rows, unread=(9,), steps=(step_row(10),)))

    def start(surroundings: Surroundings) -> None:
        surroundings.aco.answers(inbox)
        with surroundings.running() as messenger:
            arrived(messenger.lines, "messenger.reported")

        kept = board.database.rows("SELECT repository, item, listeners, concerned FROM cards")
        assert kept == [("owner/a", 7, [OWNER], [])]
        assert len(reports_held(board.database)) == 1
        with (
            signed_in(surroundings.port, board.issuer, OWNER, (LOGIN_GROUP,)) as owner,
            signed_in(surroundings.port, board.issuer, VIEWER, (LOGIN_GROUP,)) as viewer,
        ):
            [step] = owner.get(STEPS_PATH).json()["steps"]
            assert (step["repository"], step["item"]) == ("owner/a", 10)
            assert viewer.get(STEPS_PATH).json() == {"steps": [], "report": "never"}
        [not_kept] = messenger.lines.events("messenger.card_not_kept")
        assert (not_kept["item"], not_kept["code"]) == (8, "hash_differs")
        secrets = (surroundings.endpoint.client_secret, CARD_HASH_DIFFERS, *words_of(cast("JsonValue", inbox)))
        assert_nothing_leaked(messenger, surroundings.endpoint, *secrets)
        assert messenger.errors.text() == ""

    board.serve(start)


def test_a_broken_line_that_holds_a_card_leaves_no_word_of_it(board: Board) -> None:
    seat_account(AGENT_SUBJECT, owner=OWNER)
    line = card_line()

    def start(surroundings: Surroundings) -> None:
        broken = '{"jsonrpc": "2.0", "id": {id}, "result": ' + str(line["text"])
        surroundings.aco.behaves(lines=[broken], stderr=str(line["question"]))
        with surroundings.running() as messenger:
            arrived(messenger.lines, "messenger.sweep_stopped")

        assert sweep_stops(messenger.lines) == ["aco_failed"]
        secrets = (surroundings.endpoint.client_secret, *words_of(line))
        assert_nothing_leaked(messenger, surroundings.endpoint, *secrets)
        assert messenger.errors.text() == ""

    board.serve(start)


def test_a_failure_no_wait_mends_inside_a_sweep_ends_it_with_one_stderr_line(board: Board) -> None:
    seat_account(AGENT_SUBJECT, owner=OWNER)

    def start(surroundings: Surroundings) -> None:
        # The report that names a repository of this length is larger than the front takes.
        surroundings.aco.answers(inbox_answer(repository_read("owner/" + "a" * 2_000_000)))
        with surroundings.running() as messenger:
            status = messenger.exit_status()

        assert status == 1
        assert messenger.errors.text().splitlines() == ["a call to Board failed with http_413, which no wait mends"]
        assert sweep_stops(messenger.lines) == []
        assert_nothing_leaked(messenger, surroundings.endpoint, surroundings.endpoint.client_secret)

    board.serve(start)


def test_an_invitation_is_accepted_while_a_sweep_hangs(board: Board) -> None:
    seat_account(AGENT_SUBJECT, owner=OWNER)

    def start(surroundings: Surroundings) -> None:
        surroundings.aco.behaves(hangs=True)
        with (
            signed_in(surroundings.port, board.issuer, OWNER, (LOGIN_GROUP,)) as owner,
            surroundings.running() as messenger,
        ):
            arrived(messenger.lines, "messenger.started")
            wait_for(lambda: bool(surroundings.aco.starts()))
            [seated] = owner.get(CENTRE_AGENTS_PATH).json()["seated"]
            key = seated["key"]
            owner.post(CENTRE_AGENT_SEND_AWAY_PATH.format(key=key), headers=SAME_ORIGIN).raise_for_status()
            arrived(messenger.lines, "messenger.stay_lost")
            owner.post(CENTRE_AGENT_CALL_PATH.format(key=key), headers=SAME_ORIGIN).raise_for_status()
            arrived(messenger.lines, "messenger.seated")

            [hanging] = surroundings.aco.starts()
            assert surroundings.aco.left_processes() == [hanging["pid"]]
            assert sweep_stops(messenger.lines) == []

    board.serve(start)
