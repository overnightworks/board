"""The read routes a signed-in person asks, over `board serve` and a migrated database: the agent is seated at the
centre, the listener, the concerned person and a second person are signed in, and the agent asks and reports at
`/mcp`."""

import json
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING, cast

from board.tool_contract import REPORT_WAITING
from board.web.decisions import CARDS_PATH
from tests.support.calling import everyone_agrees, serve_signed_in
from tests.support.card import ask_arguments, report_arguments
from tests.support.mcp import AGENT_OWNER, CONCERNED, LISTENER, card_asked, seat_the_agent, tool_relayed

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    import httpx2
    from agents.turn import JsonObject
    from pydantic import JsonValue
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

SECOND = "second-person"


@dataclass(frozen=True)
class Scene:
    """The app served on loopback, with the listener, the concerned person and a second person signed in, and the agent
    seated at the centre that asks and reports for them."""

    issuer: FakeIssuer
    mcp_url: str
    port: int
    people: dict[str, httpx2.Client]

    def asked(self, **changes: JsonValue) -> str:
        """The hash of the card the agent asks for the listener and the concerned person, with `changes` to the ask."""
        answer = card_asked(self.issuer, self.mcp_url, self.port, ask_arguments(**changes))
        return json.loads(answer.answer.content)["card_hash"]

    def listed_to(self, subject: str, path: str = CARDS_PATH) -> httpx2.Response:
        return self.people[subject].get(path)

    def read_by(self, subject: str, path: str = CARDS_PATH) -> dict[str, object]:
        answer = self.listed_to(subject, path)
        assert answer.status_code == HTTPStatus.OK
        return answer.json()

    def cards_of(self, subject: str) -> list[dict[str, object]]:
        return cast("list[dict[str, object]]", self.read_by(subject)["cards"])

    def report_of(self, subject: str) -> object:
        return self.read_by(subject)["report"]

    def reported(self, incomplete: Sequence[JsonObject] = (), read: Sequence[str] = (), **changes: JsonValue) -> None:
        """The agent's report that nothing it asked waits, that it could not cover `incomplete` and read `read`, with
        `changes` to its arguments, for the listener and concerned of its asks."""
        arguments = {**report_arguments(incomplete=incomplete, read=read), **changes}
        answer = tool_relayed(self.issuer, self.mcp_url, self.port, REPORT_WAITING, arguments)
        assert not answer.answer.is_error, answer.answer.content


def serve_the_scene(
    database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    body: Callable[[Scene], None],
) -> None:
    """`board serve` over the migrated `database`, whose agent is seated and whose sharing list says yes for the three
    people, each signed in; `body` runs with them."""
    seat_the_agent(database)
    subjects = (LISTENER, CONCERNED, SECOND)

    def run(port: int, people: dict[str, httpx2.Client]) -> None:
        body(Scene(issuer, mcp_url, port, people))

    serve_signed_in(build_directory, issuer, subjects, run, **everyone_agrees(*subjects, AGENT_OWNER))
