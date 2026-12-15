"""The Decisions view's read, `GET /api/cards`, composed by `board serve` over a migrated database: a card an agent
asked at `/mcp` is listed to the people its listeners name and to nobody else, oldest kept first, with no account and no
set of people in the answer, and the people erase of a listener leaves her list empty."""

import json
from contextlib import ExitStack
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING

import httpx2
import pytest

from board.config.settings import REALM_PREFIX, setting_name
from board.web.decisions import CARDS_PATH
from tests.support.calling import everyone_agrees, signed_in
from tests.support.card import ASKED_BY, ASKED_ON, CARD_ITEM, CARD_REPOSITORY, ask_arguments, card
from tests.support.loopback import ToLoopbackSync
from tests.support.mcp import AGENT_SUBJECT, CONCERNED, LISTENER, card_asked, seat_the_agent
from tests.support.people import PEOPLE_CLIENT_ID, bearer, people_token, person_path
from tests.support.serve import serve_on_loopback
from tests.support.sign_in import LOGIN_GROUP, PUBLIC_ORIGIN

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pydantic import JsonValue
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

SECOND = "second-person"
PEOPLE_CLIENT_SETTING = setting_name("people_client_id", REALM_PREFIX)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


@dataclass(frozen=True)
class Scene:
    """The app served on loopback, with the listener, the concerned person and a second person signed in, and the agent
    seated at the centre that asks for them."""

    issuer: FakeIssuer
    mcp_url: str
    port: int
    people: dict[str, httpx2.Client]

    def asked(self, **changes: JsonValue) -> str:
        """The hash of the card the agent asks for the listener and the concerned person, with `changes` to the ask."""
        answer = card_asked(self.issuer, self.mcp_url, self.port, ask_arguments(**changes))
        return json.loads(answer.answer.content)["card_hash"]

    def listed_to(self, subject: str) -> httpx2.Response:
        return self.people[subject].get(CARDS_PATH)

    def cards_of(self, subject: str) -> list[dict[str, object]]:
        answer = self.listed_to(subject)
        assert answer.status_code == HTTPStatus.OK
        return answer.json()["cards"]


def serve_the_cards(
    database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    body: Callable[[Scene], None],
) -> None:
    """`board serve` over the migrated `database`, whose agent is seated and whose sharing list says yes for the three
    people, each signed in; `body` runs with them."""
    seat_the_agent(database)

    def run(port: int) -> None:
        with ExitStack() as stack:
            people = {
                subject: stack.enter_context(signed_in(port, issuer, subject, (LOGIN_GROUP,)))
                for subject in (LISTENER, CONCERNED, SECOND)
            }
            body(Scene(issuer, mcp_url, port, people))

    serve_on_loopback(build_directory, issuer, run, **everyone_agrees(LISTENER, CONCERNED, SECOND))


def test_the_listener_lists_the_card_the_agent_asked_with_its_card_and_its_desk_and_day(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        card_hash = scene.asked()

        assert scene.cards_of(LISTENER) == [
            {
                "repository": CARD_REPOSITORY,
                "item": CARD_ITEM,
                "card_hash": card_hash,
                "asked_by": ASKED_BY,
                "asked_on": ASKED_ON,
                "card": card(),
            }
        ]

    serve_the_cards(migrated_database, build_directory, issuer, mcp_url, read)


def test_the_answer_holds_no_account_and_no_set_of_people(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        scene.asked()

        answer = scene.listed_to(LISTENER)

        assert set(answer.json()) == {"cards"}
        assert not any(subject in answer.text for subject in (AGENT_SUBJECT, LISTENER, CONCERNED, SECOND))

    serve_the_cards(migrated_database, build_directory, issuer, mcp_url, read)


@pytest.mark.parametrize(
    "subject",
    [
        pytest.param(SECOND, id="a-second-person"),
        pytest.param(CONCERNED, id="a-person-the-card-is-only-concerned-with"),
    ],
)
def test_a_person_the_cards_listeners_do_not_name_lists_none(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str, subject: str
) -> None:
    def read(scene: Scene) -> None:
        scene.asked()

        assert scene.cards_of(subject) == []

    serve_the_cards(migrated_database, build_directory, issuer, mcp_url, read)


def test_the_cards_come_oldest_kept_first(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        scene.asked(item=9)
        scene.asked(item=7)

        assert [each["item"] for each in scene.cards_of(LISTENER)] == [9, 7]

    serve_the_cards(migrated_database, build_directory, issuer, mcp_url, read)


def test_after_the_people_erase_of_the_listener_her_list_is_empty(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(PEOPLE_CLIENT_SETTING, PEOPLE_CLIENT_ID)

    def read(scene: Scene) -> None:
        scene.asked()
        assert scene.cards_of(LISTENER)

        with httpx2.Client(base_url=PUBLIC_ORIGIN, transport=ToLoopbackSync(scene.port)) as machine:
            erased = machine.delete(person_path(LISTENER), headers=bearer(people_token(issuer)))
        assert erased.status_code == HTTPStatus.OK
        assert scene.listed_to(LISTENER).status_code == HTTPStatus.UNAUTHORIZED
        with signed_in(scene.port, issuer, LISTENER, (LOGIN_GROUP,)) as again:
            assert again.get(CARDS_PATH).json() == {"cards": []}

    serve_the_cards(migrated_database, build_directory, issuer, mcp_url, read)
