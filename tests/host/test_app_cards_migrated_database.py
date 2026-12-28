"""The Decisions view's read, `GET /api/cards`, composed by `board serve` over a migrated database: a card an agent
asked at `/mcp` is listed to the people its listeners name and to nobody else, oldest kept first, the reports whose
listeners name the reader are summed into what Board knows of her cards, with no account and no set of people in the
answer, and the people erase of a listener leaves her list empty and Board without a report of hers."""

from datetime import UTC, datetime, timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, cast

import httpx2
import pytest
from webauth.ports import AccountKind

from board.tool_contract import REPORT_FRESH_FOR
from board.web.decisions import CARDS_PATH
from tests.support.calling import signed_in
from tests.support.card import (
    ASKED_BY,
    ASKED_ON,
    CARD_ITEM,
    CARD_REPOSITORY,
    card,
)
from tests.support.loopback import ToLoopbackSync
from tests.support.mcp import AGENT_SUBJECT, CONCERNED, LISTENER
from tests.support.people import bearer, people_token, person_path, seed_account, seed_report
from tests.support.sign_in import LOGIN_GROUP, PUBLIC_ORIGIN
from tests.support.signed_in_scene import SECOND, serve_the_scene

if TYPE_CHECKING:
    from pathlib import Path

    from agents.turn import JsonObject
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase
    from tests.support.signed_in_scene import Scene

OTHER_AGENT = "other-agent"
THIRD_AGENT = "third-agent"

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def whole(entry: JsonObject) -> JsonObject:
    """The answer's entry of a whole repository, which numbers no item."""
    return {**entry, "item": None}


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

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_the_answer_holds_no_account_and_no_set_of_people(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        scene.asked()
        scene.reported()

        answer = scene.listed_to(LISTENER)

        assert set(answer.json()) == {"cards", "report"}
        assert set(answer.json()["report"]) == {"reported_at", "fresh", "incomplete"}
        assert not any(subject in answer.text for subject in (AGENT_SUBJECT, LISTENER, CONCERNED, SECOND))

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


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

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_the_cards_come_oldest_kept_first(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        scene.asked(item=9)
        scene.asked(item=7)

        assert [each["item"] for each in scene.cards_of(LISTENER)] == [9, 7]

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


@pytest.mark.parametrize(
    ("listeners", "concerned"),
    [
        pytest.param(None, None, id="no-report-at-all"),
        pytest.param((SECOND,), (LISTENER,), id="a-report-that-names-the-reader-only-as-concerned"),
        pytest.param((SECOND,), (CONCERNED,), id="a-report-that-does-not-name-the-reader"),
    ],
)
def test_a_reader_no_report_names_as_listener_is_told_that_none_came(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    listeners: tuple[str, ...] | None,
    concerned: tuple[str, ...] | None,
) -> None:
    def read(scene: Scene) -> None:
        if listeners is not None and concerned is not None:
            seed_report(
                migrated_database,
                AGENT_SUBJECT,
                listeners=listeners,
                concerned=concerned,
                incomplete=[{"repository": CARD_REPOSITORY}],
            )

        assert scene.report_of(LISTENER) == "never"

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


@pytest.mark.parametrize(
    ("age", "fresh"),
    [
        pytest.param(REPORT_FRESH_FOR - timedelta(minutes=1), True, id="within-the-span-is-fresh"),
        pytest.param(REPORT_FRESH_FOR + timedelta(minutes=1), False, id="beyond-the-span-is-old"),
    ],
)
def test_a_listener_reads_the_time_of_her_report_and_whether_it_is_still_fresh(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    age: timedelta,
    fresh: bool,
) -> None:
    def read(scene: Scene) -> None:
        reported_at = datetime.now(UTC) - age
        seed_report(migrated_database, AGENT_SUBJECT, listeners=[LISTENER], reported_at=reported_at)

        report = cast("dict[str, object]", scene.report_of(LISTENER))

        assert datetime.fromisoformat(cast("str", report["reported_at"])) == reported_at
        assert (report["fresh"], report["incomplete"]) == (fresh, [])

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_the_reports_that_name_a_listener_sum_to_the_oldest_time_and_every_entry_once(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    shared: JsonObject = {"repository": "owner/shared"}
    one_item: JsonObject = {"repository": "owner/items", "item": 1409}

    def read(scene: Scene) -> None:
        for account in (OTHER_AGENT, THIRD_AGENT):
            seed_account(migrated_database, account, kind=AccountKind.AGENT)
        now = datetime.now(UTC)
        oldest = now - REPORT_FRESH_FOR - timedelta(minutes=1)
        seed_report(migrated_database, AGENT_SUBJECT, listeners=[LISTENER], incomplete=[shared], reported_at=now)
        seed_report(
            migrated_database, OTHER_AGENT, listeners=[LISTENER], incomplete=[shared, one_item], reported_at=oldest
        )
        seed_report(
            migrated_database,
            THIRD_AGENT,
            listeners=[SECOND],
            concerned=[LISTENER],
            incomplete=[{"repository": "owner/of-another"}],
            reported_at=oldest - timedelta(days=1),
        )

        report = cast("dict[str, object]", scene.report_of(LISTENER))

        assert datetime.fromisoformat(cast("str", report["reported_at"])) == oldest
        assert (report["fresh"], report["incomplete"]) == (False, [whole(shared), one_item])

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_a_repository_board_added_to_a_report_is_an_entry_like_one_that_was_sent(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    sent: JsonObject = {"repository": "owner/b", "item": 3}

    def read(scene: Scene) -> None:
        scene.asked()
        scene.reported(incomplete=[sent])

        report = cast("dict[str, object]", scene.report_of(LISTENER))

        assert (report["fresh"], report["incomplete"]) == (True, [sent, whole({"repository": CARD_REPOSITORY})])

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


@pytest.mark.usefixtures("people_client")
def test_after_the_people_erase_of_the_listener_her_list_is_empty(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        scene.asked()
        assert scene.cards_of(LISTENER)

        with httpx2.Client(base_url=PUBLIC_ORIGIN, transport=ToLoopbackSync(scene.port)) as machine:
            erased = machine.delete(person_path(LISTENER), headers=bearer(people_token(issuer)))
        assert erased.status_code == HTTPStatus.OK
        assert scene.listed_to(LISTENER).status_code == HTTPStatus.UNAUTHORIZED
        with signed_in(scene.port, issuer, LISTENER, (LOGIN_GROUP,)) as again:
            assert again.get(CARDS_PATH).json() == {"cards": [], "report": "never"}

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)
