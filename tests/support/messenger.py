"""What `board-messenger` meets in a test: a stand-in for the realm's token endpoint, which grants the tokens the
issuer that runs in the test signs, the environment that points the messenger at it, the waits of its loop and its
process, and what Board's server declares to it and is sent."""

import asyncio
import queue
import subprocess
import sys
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path
from typing import IO, TYPE_CHECKING, NoReturn, cast
from urllib.parse import parse_qs

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from logline.testing import LogStream

from board.config.settings import MESSENGER_PREFIX, setting_name
from board.tool_contract import REPORT_FRESH_FOR
from board.web.ask import ask_tool
from board.web.report import report_tool
from tests.support.access_token import TOKEN_LIFETIME_SECONDS
from tests.support.aco_stand_in import step_row
from tests.support.loopback import LOOPBACK_HOST, bound_loopback_socket, serving_on_loopback
from tests.support.mcp import AGENT_SUBJECT, resource_token
from tests.support.sign_in import MCP_SCOPE
from tests.support.waiting import WAIT_SECONDS

if TYPE_CHECKING:
    from collections.abc import Callable, Generator, Mapping

    from agents.tools import ToolDeclaration
    from agents.turn import JsonObject
    from fastapi import Request
    from webauth.testing import FakeIssuer

MESSENGER_CLIENT_ID = "agent-babbage"
MESSENGER_NAME = "Babbage"
MESSENGER_LOGGER = "board.messenger"
TOKEN_PATH = "/token"
# The time from one sweep's start to the next: three fit into the time a report counts as fresh.
THE_INTERVAL_SECONDS = REPORT_FRESH_FOR.total_seconds() / 3
# CI installs no script of Board's, so the process runs the module from the sources.
SOURCES = Path(__file__).parents[2] / "src"


@dataclass
class TokenEndpoint:
    """The realm's token endpoint as the messenger sees it. It grants the messenger's client, shown its secret, a token
    for `audience`; `status` makes it refuse every grant and `claims` replace the claims of what it grants."""

    issuer: FakeIssuer
    audience: str
    client_secret: str
    url: str = ""
    status: HTTPStatus = HTTPStatus.OK
    claims: Mapping[str, object] = field(default_factory=dict[str, object])
    secrets_received: list[str] = field(default_factory=list[str])
    granted: list[str] = field(default_factory=list[str])

    async def grant(self, request: Request) -> JSONResponse:
        form = {name: values[0] for name, values in parse_qs((await request.body()).decode()).items()}
        self.secrets_received.append(form["client_secret"])
        if self.status is not HTTPStatus.OK:
            return JSONResponse({"error": "refused"}, status_code=self.status)
        asked = (form["grant_type"], form["client_id"], form["client_secret"], form["scope"])
        if asked != ("client_credentials", MESSENGER_CLIENT_ID, self.client_secret, MCP_SCOPE):
            return JSONResponse({"error": "invalid_client"}, status_code=HTTPStatus.UNAUTHORIZED)
        claims = {"azp": MESSENGER_CLIENT_ID, "agent_name": MESSENGER_NAME, **self.claims}
        token = resource_token(self.issuer, self.audience, AGENT_SUBJECT, claims)
        self.granted.append(token)
        return JSONResponse({"access_token": token, "token_type": "Bearer", "expires_in": TOKEN_LIFETIME_SECONDS})


@contextmanager
def token_endpoint(issuer: FakeIssuer, audience: str, client_secret: str) -> Generator[TokenEndpoint]:
    """The stand-in served on loopback, its `url` naming it, while the block runs."""
    endpoint = TokenEndpoint(issuer, audience, client_secret)
    app = FastAPI()
    app.add_route(TOKEN_PATH, endpoint.grant, methods=["POST"])
    with bound_loopback_socket() as listener, serving_on_loopback(app, listener):
        endpoint.url = f"http://{LOOPBACK_HOST}:{listener.getsockname()[1]}{TOKEN_PATH}"
        yield endpoint


async def never_waits(seconds: float) -> None:
    """The wait of a messenger that has no outage to wait out."""
    raise AssertionError(f"the messenger waited {seconds} seconds")


async def holds_forever(seconds: float) -> None:
    """The wait of a loop that runs once and then stays out of the test's way."""
    await asyncio.Event().wait()


class SweptEnoughError(Exception):
    """Raised by the wait after the last sweep a test asked for."""


@dataclass
class SweepWait:
    """The sweep loop's wait: it takes each wait's seconds, runs what the test has happen between two sweeps and ends
    the loop after `sweeps` sweeps."""

    sweeps: int
    between: Callable[[float], None] = lambda _seconds: None
    waited: list[float] = field(default_factory=list[float])

    async def __call__(self, seconds: float) -> None:
        self.waited.append(seconds)
        if len(self.waited) == self.sweeps:
            raise SweptEnoughError
        self.between(seconds)


def sweep_stops(lines: LogStream) -> list[object]:
    """The code of each sweep the log says sent no report."""
    return [code for event, code in told(lines, MESSENGER_LOGGER) if event == "messenger.sweep_stopped"]


class HeldWait:
    """The messenger's wait, held: the test takes each wait's seconds and then lets it end."""

    def __init__(self) -> None:
        self._asked: queue.Queue[tuple[float, asyncio.AbstractEventLoop, asyncio.Event]] = queue.Queue()

    async def __call__(self, seconds: float) -> None:
        released = asyncio.Event()
        self._asked.put((seconds, asyncio.get_running_loop(), released))
        await released.wait()

    def seconds(self) -> float:
        """The seconds of the next wait, once the messenger starts it; the wait ends."""
        seconds, loop, released = self._asked.get(timeout=WAIT_SECONDS)
        loop.call_soon_threadsafe(released.set)
        return seconds


def told(lines: LogStream, logger_prefix: str = "") -> list[tuple[object, object]]:
    """Each line under `logger_prefix`: its event, with whether its seat stood or the code it names."""
    return [(line["event"], line.get("seated", line.get("code"))) for line in lines.all(logger_prefix=logger_prefix)]


def arrived(lines: LogStream, event: str, count: int = 1) -> None:
    """Blocks until the messenger logged `event` `count` times."""
    lines.wait_for(event, logger=MESSENGER_LOGGER, count=count, timeout=WAIT_SECONDS)


@dataclass(frozen=True)
class MessengerProcess:
    """`board-messenger` as a process of its own: its stdout as log lines, its stderr as written, and its home and
    working directory, both empty at its start."""

    process: subprocess.Popen[str]
    lines: LogStream
    errors: LogStream
    home: Path
    working_directory: Path
    readers: list[threading.Thread] = field(default_factory=list[threading.Thread])

    def exit_status(self) -> int:
        """The status of a process that ends by itself, once its output is read to the end."""
        status = self.process.wait(timeout=WAIT_SECONDS)
        self._drained()
        return status

    def stop(self) -> None:
        """Ends the process as systemd stops a unit, and reads its output to the end."""
        self.process.terminate()
        self.process.wait(timeout=WAIT_SECONDS)
        self._drained()

    def new_files(self) -> list[Path]:
        return [*self.home.rglob("*"), *self.working_directory.rglob("*")]

    def _drained(self) -> None:
        for reader in self.readers:
            reader.join(WAIT_SECONDS)


def _read_into(pipe: IO[str], captured: LogStream) -> threading.Thread:
    def pump() -> None:
        with pipe:
            for line in pipe:
                captured.write(line)

    reader = threading.Thread(target=pump, daemon=True)
    reader.start()
    return reader


@contextmanager
def running_messenger(environment: Mapping[str, str], directory: Path) -> Generator[MessengerProcess]:
    """The command run with `environment` and nothing else of the test's, its home and its working directory new
    ones under `directory`; it is stopped when the block ends."""
    home, working_directory = directory / "home", directory / "cwd"
    home.mkdir(parents=True)
    working_directory.mkdir()
    process = subprocess.Popen(
        [sys.executable, "-m", "board.messenger.main"],
        env={**environment, "HOME": str(home), "PYTHONPATH": str(SOURCES)},
        cwd=working_directory,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    assert process.stdout is not None
    assert process.stderr is not None
    running = MessengerProcess(process, LogStream(), LogStream(), home, working_directory)
    running.readers.extend((_read_into(process.stdout, running.lines), _read_into(process.stderr, running.errors)))
    try:
        yield running
    finally:
        running.stop()


def messenger_environment(origin: str, endpoint: TokenEndpoint, directory: Path) -> dict[str, str]:
    """The environment `board-messenger` reads for the Board at `origin`, with the secret the endpoint expects in a
    file of `directory`."""
    secret_file = directory / "centre-client.secret"
    secret_file.write_text(endpoint.client_secret + "\n")
    values = {
        "origin": origin,
        "token_endpoint": endpoint.url,
        "client_id": MESSENGER_CLIENT_ID,
        "scope": MCP_SCOPE,
        "client_secret_file": str(secret_file),
    }
    return {setting_name(name, MESSENGER_PREFIX): value for name, value in values.items()}


async def _never_reached(**_given: object) -> NoReturn:
    raise AssertionError("no call reaches Board through a declaration")


def _never_asked_the_time() -> NoReturn:
    raise AssertionError("no call reaches Board through a declaration")


def board_declares() -> tuple[ToolDeclaration, ...]:
    """`ask` and `report_waiting` as Board's server declares them."""
    return (ask_tool(_never_reached).declaration, report_tool(_never_reached, _never_asked_the_time).declaration)


def declared_parameters(name: str) -> JsonObject:
    """A copy of the parameters the tool `name` declares, free to change."""
    [tool] = [tool for tool in board_declares() if tool.name == name]
    return tool.model_dump()["parameters"]


def with_the_parameters(name: str, parameters: Mapping[str, object]) -> tuple[ToolDeclaration, ...]:
    """`board_declares()` whose tool `name` declares `parameters`."""
    return tuple(
        tool if tool.name != name else tool.model_copy(update={"parameters": parameters, "facts": None})
        for tool in board_declares()
    )


def without_the_argument(name: str, argument: str) -> tuple[ToolDeclaration, ...]:
    """`board_declares()` whose tool `name` does not take `argument`."""
    parameters = declared_parameters(name)
    del cast("JsonObject", parameters["properties"])[argument]
    return with_the_parameters(name, parameters)


def sent_step(item: int) -> dict[str, object]:
    """`step_row(item)` of `owner/a` as the report sends it."""
    printed = step_row(item)
    return {
        "repository": "owner/a",
        "item": item,
        "step": printed["step"],
        "since": printed["since"],
        "asked_by": "a",
        "purpose": printed["purpose"],
        "paste": printed["paste"],
        "expected": printed["expected"],
    }
