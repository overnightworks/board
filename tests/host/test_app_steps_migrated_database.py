"""The read of the waiting steps, `GET /api/steps`, composed by `board serve` over a migrated database: the steps an
agent reports at `/mcp` are listed to the people the report's listeners name and to nobody else, oldest first, and what
those reports say of them is summed, with no account and no set of people in the answer."""

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, cast

import pytest
from webauth.ports import AccountKind

from board.tool_contract import REPORT_FRESH_FOR
from board.web.commands import STEPS_PATH
from tests.support.card import CARD_REPOSITORY, waiting_step
from tests.support.mcp import AGENT_SUBJECT, CONCERNED, LISTENER
from tests.support.people import seed_account, seed_report
from tests.support.signed_in_scene import SECOND, serve_the_scene

if TYPE_CHECKING:
    from pathlib import Path

    from agents.turn import JsonObject
    from pydantic import JsonValue
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase
    from tests.support.signed_in_scene import Scene

OTHER_AGENT = "other-agent"
NOTHING_REPORTED: JsonObject = {"steps": [], "report": "never"}

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("logging_restored", "sign_in_settings")]


def steps_of(scene: Scene, subject: str) -> list[object]:
    return cast("list[object]", scene.read_by(subject, STEPS_PATH)["steps"])


def report_of(scene: Scene, subject: str) -> dict[str, object]:
    return cast("dict[str, object]", scene.read_by(subject, STEPS_PATH)["report"])


def reported_at_of(report: dict[str, object]) -> datetime:
    return datetime.fromisoformat(cast("str", report["reported_at"]))


def test_the_listener_reads_the_steps_the_agent_reported_the_oldest_first(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    newest = waiting_step(item=2, since="2026-12-03")
    oldest = waiting_step(item=9, since="2026-12-01", repository="owner/s")
    second_of_the_day = waiting_step(item=1, since="2026-12-02", repository="owner/s")
    first_of_the_day = waiting_step(item=8, since="2026-12-02")
    third_of_the_day = waiting_step(item=4, since="2026-12-02", repository="owner/s")

    def read(scene: Scene) -> None:
        sent: list[JsonValue] = [newest, third_of_the_day, oldest, second_of_the_day, first_of_the_day]
        scene.reported(read=[CARD_REPOSITORY, "owner/s"], steps=sent)

        assert steps_of(scene, LISTENER) == [oldest, first_of_the_day, second_of_the_day, third_of_the_day, newest]
        report = report_of(scene, LISTENER)
        assert (report["fresh"], report["incomplete"]) == (True, [])

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


@pytest.mark.parametrize(
    "subject",
    [
        pytest.param(CONCERNED, id="a-person-the-report-is-only-concerned-with"),
        pytest.param(SECOND, id="another-person"),
    ],
)
def test_a_person_the_reports_listeners_do_not_name_reads_never_and_no_step(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str, subject: str
) -> None:
    def read(scene: Scene) -> None:
        scene.reported(read=[CARD_REPOSITORY], steps=[waiting_step()])

        assert scene.read_by(subject, STEPS_PATH) == NOTHING_REPORTED

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_the_asking_account_that_is_no_listener_reads_never_and_no_step(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        seed_report(migrated_database, SECOND, listeners=[LISTENER], steps=[waiting_step()])

        assert scene.read_by(SECOND, STEPS_PATH) == NOTHING_REPORTED

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_the_answer_holds_no_account_and_no_set_of_people(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        scene.reported(read=[CARD_REPOSITORY], steps=[waiting_step()])

        answer = scene.listed_to(LISTENER, STEPS_PATH)

        assert set(answer.json()) == {"steps", "report"}
        assert set(answer.json()["report"]) == {"reported_at", "fresh", "incomplete"}
        assert not any(subject in answer.text for subject in (AGENT_SUBJECT, LISTENER, CONCERNED, SECOND))

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_a_later_report_without_steps_leaves_the_reader_told_that_none_came(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        scene.reported(read=[CARD_REPOSITORY], steps=[waiting_step()])
        assert steps_of(scene, LISTENER)

        scene.reported(read=[CARD_REPOSITORY])

        assert scene.read_by(LISTENER, STEPS_PATH) == NOTHING_REPORTED

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_a_report_whose_steps_came_at_another_time_hands_the_reader_no_step(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    def read(scene: Scene) -> None:
        now = datetime.now(UTC)
        seed_report(
            migrated_database,
            AGENT_SUBJECT,
            listeners=[LISTENER],
            reported_at=now,
            steps=[waiting_step()],
            steps_reported_at=now - timedelta(seconds=1),
        )

        assert scene.read_by(LISTENER, STEPS_PATH) == NOTHING_REPORTED

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


@pytest.mark.parametrize(
    ("steps", "came_with_it"),
    [
        pytest.param(None, True, id="a-report-without-steps"),
        pytest.param([waiting_step(item=1)], False, id="a-report-whose-steps-came-at-another-time"),
    ],
)
def test_a_second_report_naming_the_reader_that_says_nothing_of_steps_makes_the_answer_not_fresh(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    steps: list[JsonObject] | None,
    came_with_it: bool,
) -> None:
    def read(scene: Scene) -> None:
        seed_account(migrated_database, OTHER_AGENT, kind=AccountKind.AGENT)
        now = datetime.now(UTC)
        seed_report(migrated_database, AGENT_SUBJECT, listeners=[LISTENER], reported_at=now, steps=[waiting_step()])
        seed_report(
            migrated_database,
            OTHER_AGENT,
            listeners=[LISTENER],
            reported_at=now - timedelta(seconds=30),
            steps=steps,
            steps_reported_at=None if came_with_it else now,
        )

        assert steps_of(scene, LISTENER) == [waiting_step()]
        report = report_of(scene, LISTENER)
        assert (reported_at_of(report), report["fresh"]) == (now, False)

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


@pytest.mark.parametrize(
    ("age", "fresh"),
    [
        pytest.param(REPORT_FRESH_FOR - timedelta(minutes=1), True, id="within-the-span-is-fresh"),
        pytest.param(REPORT_FRESH_FOR + timedelta(minutes=1), False, id="beyond-the-span-is-old"),
    ],
)
def test_the_oldest_time_of_the_reports_says_whether_the_steps_are_still_fresh(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    age: timedelta,
    fresh: bool,
) -> None:
    def read(scene: Scene) -> None:
        seed_account(migrated_database, OTHER_AGENT, kind=AccountKind.AGENT)
        oldest = datetime.now(UTC) - age
        seed_report(migrated_database, AGENT_SUBJECT, listeners=[LISTENER], steps=[])
        seed_report(migrated_database, OTHER_AGENT, listeners=[LISTENER], reported_at=oldest, steps=[])

        report = report_of(scene, LISTENER)

        assert (reported_at_of(report), report["fresh"], steps_of(scene, LISTENER)) == (oldest, fresh, [])

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_the_gaps_of_every_report_naming_the_reader_are_listed_once(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    shared: JsonObject = {"repository": "owner/shared"}
    one_item: JsonObject = {"repository": "owner/items", "item": 1409}

    def read(scene: Scene) -> None:
        seed_account(migrated_database, OTHER_AGENT, kind=AccountKind.AGENT)
        seed_report(migrated_database, AGENT_SUBJECT, listeners=[LISTENER], incomplete=[shared], steps=[])
        seed_report(migrated_database, OTHER_AGENT, listeners=[LISTENER], incomplete=[shared, one_item])

        assert report_of(scene, LISTENER)["incomplete"] == [{**shared, "item": None}, one_item]

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)


def test_equal_steps_of_two_reports_are_listed_once_and_differing_ones_both(
    migrated_database: ScratchDatabase, build_directory: Path, issuer: FakeIssuer, mcp_url: str
) -> None:
    equal = waiting_step(item=1)
    told_one_way = waiting_step(item=2)
    told_another_way = waiting_step(item=2, paste="make anderer-schluessel")

    def read(scene: Scene) -> None:
        seed_account(migrated_database, OTHER_AGENT, kind=AccountKind.AGENT)
        now = datetime.now(UTC)
        seed_report(
            migrated_database,
            AGENT_SUBJECT,
            listeners=[LISTENER],
            reported_at=now - timedelta(seconds=30),
            steps=[equal, told_one_way],
        )
        seed_report(
            migrated_database, OTHER_AGENT, listeners=[LISTENER], reported_at=now, steps=[equal, told_another_way]
        )

        assert steps_of(scene, LISTENER) == [equal, told_one_way, told_another_way]

    serve_the_scene(migrated_database, build_directory, issuer, mcp_url, read)
