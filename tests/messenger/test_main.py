"""`board-messenger` from its settings to its first call: what ends it at once with one stderr line and exit 1, and
how it keeps the token it mints from the secret file."""

import re
import signal
from contextlib import contextmanager
from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from board.config.settings import MESSENGER_PREFIX, setting_name
from board.messenger.main import main
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket
from tests.support.messenger import (
    TokenEndpoint,
    holds_forever,
    messenger_environment,
    never_waits,
    token_endpoint,
)
from tests.support.sign_in import new_secret

if TYPE_CHECKING:
    import socket
    from collections.abc import Generator

    from webauth.testing import FakeIssuer

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored")]

ORIGIN = setting_name("origin", MESSENGER_PREFIX)
TOKEN_ENDPOINT = setting_name("token_endpoint", MESSENGER_PREFIX)
CLIENT_ID = setting_name("client_id", MESSENGER_PREFIX)
SCOPE = setting_name("scope", MESSENGER_PREFIX)
SECRET_FILE = setting_name("client_secret_file", MESSENGER_PREFIX)


@dataclass(frozen=True)
class Surroundings:
    """The token endpoint and the Board's address the environment names; nothing listens at that address until the
    test makes the socket listen."""

    endpoint: TokenEndpoint
    board: socket.socket
    secret_file: Path


@pytest.fixture
def surroundings(
    issuer: FakeIssuer, mcp_url: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[Surroundings]:
    with token_endpoint(issuer, mcp_url, new_secret()) as endpoint, bound_loopback_socket() as board:
        origin = f"http://{LOOPBACK_HOST}:{board.getsockname()[1]}"
        environment = messenger_environment(origin, endpoint, tmp_path)
        for name, value in environment.items():
            monkeypatch.setenv(name, value)
        yield Surroundings(endpoint, board, Path(environment[SECRET_FILE]))


@contextmanager
def ends_with_one_line() -> Generator[list[str]]:
    """Expects `main` to end as `sys.exit` does with a line, which prints it on stderr and exits 1; it yields the
    list the lines are put in."""
    lines: list[str] = []
    with pytest.raises(SystemExit) as ended:
        yield lines
    assert isinstance(ended.value.code, str)
    lines.extend(ended.value.code.split("\n"))


def the_line_main_ends_with() -> str:
    with ends_with_one_line() as lines:
        main(wait=never_waits, sweep_wait=holds_forever)
    [line] = lines
    return line


@pytest.mark.parametrize(
    ("setting", "value", "line"),
    [
        *(
            pytest.param(setting, None, f"{setting} is missing", id=f"{setting.lower()}-unset")
            for setting in (ORIGIN, TOKEN_ENDPOINT, CLIENT_ID, SCOPE, SECRET_FILE)
        ),
        pytest.param(CLIENT_ID, "", f"{CLIENT_ID} is missing", id="an-empty-client-id"),
        pytest.param(ORIGIN, "https://board.test/mcp", f"{ORIGIN} is malformed", id="an-origin-with-a-path"),
        pytest.param(ORIGIN, "http://127.0.0.1:abc", f"{ORIGIN} is malformed", id="a-port-that-is-no-number"),
        pytest.param(ORIGIN, "http://127.0.0.1:99999", f"{ORIGIN} is malformed", id="a-port-out-of-range"),
        pytest.param(ORIGIN, "http://lo calhost:1", f"{ORIGIN} is malformed", id="a-space-in-the-host"),
        pytest.param(ORIGIN, "http://1.2.3.999", f"{ORIGIN} is malformed", id="a-host-that-is-no-ipv4-address"),
        pytest.param(TOKEN_ENDPOINT, "the-realm", f"{TOKEN_ENDPOINT} is malformed", id="no-url"),
        pytest.param(
            TOKEN_ENDPOINT, "http://☃..com/token", f"{TOKEN_ENDPOINT} is malformed", id="a-host-that-cannot-be-encoded"
        ),
        pytest.param(SECRET_FILE, "centre-client.secret", f"{SECRET_FILE} is malformed", id="a-relative-path"),
    ],
)
def test_a_missing_or_malformed_setting_ends_it_with_its_line(
    surroundings: Surroundings, monkeypatch: pytest.MonkeyPatch, setting: str, value: str | None, line: str
) -> None:
    if value is None:
        monkeypatch.delenv(setting)
    else:
        monkeypatch.setenv(setting, value)

    assert the_line_main_ends_with() == line


def test_several_bad_settings_end_it_with_one_line_each(
    surroundings: Surroundings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv(ORIGIN)
    monkeypatch.delenv(SCOPE)

    with ends_with_one_line() as lines:
        main(wait=never_waits, sweep_wait=holds_forever)

    assert lines == [f"{ORIGIN} is missing", f"{SCOPE} is missing"]


@pytest.mark.parametrize(
    ("content", "line"),
    [
        pytest.param(None, f"{SECRET_FILE} names a file that cannot be read", id="missing"),
        pytest.param("\n", f"{SECRET_FILE} names an empty file", id="empty"),
    ],
)
def test_an_unusable_secret_file_ends_it_before_any_grant(
    surroundings: Surroundings, content: str | None, line: str
) -> None:
    if content is None:
        surroundings.secret_file.unlink()
    else:
        surroundings.secret_file.write_text(content)

    assert the_line_main_ends_with() == line
    assert surroundings.endpoint.secrets_received == []


@pytest.mark.parametrize(
    ("claims", "line"),
    [
        pytest.param({"agent_owner": None}, "names no owner", id="no-owner"),
        pytest.param({"agent_owner": ""}, "names no owner", id="an-empty-owner"),
        pytest.param({"agent_owner": 7}, "names no owner", id="an-owner-that-is-no-text"),
        pytest.param({"agent_name": ""}, "the realm's token endpoint granted no usable token", id="a-malformed-token"),
    ],
)
def test_an_unusable_token_ends_it_before_any_call_to_board(
    surroundings: Surroundings, claims: dict[str, object], line: str
) -> None:
    surroundings.endpoint.claims = claims
    surroundings.board.listen()
    surroundings.board.setblocking(False)

    assert line in the_line_main_ends_with()
    with pytest.raises(BlockingIOError):
        surroundings.board.accept()


def test_a_defect_leaves_it_as_a_crash_and_not_as_a_one_line_ending(surroundings: Surroundings) -> None:
    async def wait(_seconds: float) -> None:
        raise RuntimeError("a defect")

    with pytest.RaisesGroup(pytest.RaisesExc(RuntimeError, match="a defect")):
        main(wait=wait, sweep_wait=holds_forever)


def test_an_error_nobody_foresaw_inside_a_sweep_ends_it_with_its_type_and_place_and_none_of_its_text(
    surroundings: Surroundings,
) -> None:
    def broken_clock() -> float:
        raise ValueError("Ein erfundener Satz aus einer Karte.")

    with ends_with_one_line() as lines:
        main(wait=holds_forever, sweep_wait=never_waits, sweep_clock=broken_clock)

    [line] = lines
    assert re.fullmatch(r"a sweep failed with ValueError in \S*test_main line \d+", line)


def test_ctrl_c_ends_it_without_a_line(surroundings: Surroundings) -> None:
    async def wait(_seconds: float) -> None:
        raise KeyboardInterrupt

    with pytest.raises(SystemExit) as ended:
        main(wait=wait, sweep_wait=holds_forever)

    assert ended.value.code == 128 + signal.SIGINT


def test_the_secret_file_is_read_at_each_mint_and_a_token_is_minted_anew_only_once_it_is_due(
    surroundings: Surroundings,
) -> None:
    first_secret, rotated = surroundings.endpoint.client_secret, new_secret()
    grants_at_each_wait: list[int] = []
    now = [0.0]

    async def wait(_seconds: float) -> None:
        grants_at_each_wait.append(len(surroundings.endpoint.granted))
        if len(grants_at_each_wait) == 2:
            surroundings.secret_file.write_text(rotated + "\n")
            surroundings.endpoint.client_secret = rotated
            now[0] += 3600
        elif len(grants_at_each_wait) == 3:
            surroundings.endpoint.status = HTTPStatus.UNAUTHORIZED
            now[0] += 3600

    with ends_with_one_line():
        main(wait=wait, clock=lambda: now[0], sweep_wait=holds_forever)

    assert grants_at_each_wait == [1, 1, 2]
    assert surroundings.endpoint.secrets_received == [first_secret, rotated, rotated]
