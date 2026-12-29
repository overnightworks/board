"""aco's answer to `read_inbox` as what waits, what was not covered and was read, or why the sweep sends nothing."""

from typing import TYPE_CHECKING

import pytest

from board.messenger.inbox import Gap, Inbox, Line, Step, Stopped, inbox_of
from board.tool_contract import MOST_ENTRIES
from tests.support.aco_stand_in import inbox_answer, item_row, repository_read, step_row, without
from tests.support.card import card_line

if TYPE_CHECKING:
    from collections.abc import Mapping

pytestmark = pytest.mark.integration

UNAVAILABLE = {"repository": "owner/gone", "unavailable": "a made up reason"}
READ = repository_read("owner/a", item_row(7, card_line()))


def unreadable(repository: str | None) -> dict[str, object]:
    return {"directory": "/made/up", "reason": "a made up reason", "repository": repository}


def test_the_lines_of_every_repository_read_in_full_wait_under_their_repository_and_item() -> None:
    first, second = card_line(), card_line(text="Ein anderer Satz.")

    inbox = inbox_of(inbox_answer(READ, repository_read("owner/b", item_row(3, first, second)), repository_read("o/c")))

    assert inbox == Inbox(
        lines=(Line("owner/a", 7, card_line()), Line("owner/b", 3, first), Line("owner/b", 3, second)),
        read=("owner/a", "owner/b", "o/c"),
        gaps=(),
        steps=(),
    )


def test_the_steps_of_every_repository_read_in_full_wait_under_their_repository_and_item() -> None:
    inbox = inbox_of(
        inbox_answer(
            repository_read("owner/a", steps=(step_row(7),)),
            repository_read("owner/b", steps=(step_row(3), step_row(4))),
            UNAVAILABLE,
        )
    )

    assert isinstance(inbox, Inbox)
    assert inbox.steps == (
        Step("owner/a", 7, step_row(7)),
        Step("owner/b", 3, step_row(3)),
        Step("owner/b", 4, step_row(4)),
    )


@pytest.mark.parametrize(
    ("answer", "read", "gaps"),
    [
        pytest.param(
            inbox_answer(READ, UNAVAILABLE), ("owner/a",), (Gap("owner/gone"),), id="an-unavailable-repository"
        ),
        pytest.param(
            inbox_answer(READ, unreadable=[unreadable("owner/b")]),
            ("owner/a",),
            (Gap("owner/b"),),
            id="an-unreadable-checkout-with-its-name",
        ),
        pytest.param(
            inbox_answer(repository_read("owner/a", unread=[12, 13])),
            ("owner/a",),
            (Gap("owner/a", 12), Gap("owner/a", 13)),
            id="unread-items",
        ),
        pytest.param(
            inbox_answer(READ, unreadable=[unreadable("owner/a"), unreadable("owner/a")]),
            ("owner/a",),
            (Gap("owner/a"),),
            id="a-second-clone-of-a-read-repository-once",
        ),
    ],
)
def test_what_was_not_read_stays_and_is_named(
    answer: Mapping[str, object], read: tuple[str, ...], gaps: tuple[Gap, ...]
) -> None:
    inbox = inbox_of(answer)

    assert isinstance(inbox, Inbox)
    assert (inbox.read, inbox.gaps) == (read, gaps)


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        pytest.param(None, "malformed", id="no-structured-answer"),
        pytest.param({"repositories": []}, "malformed", id="another-shape"),
        pytest.param(
            inbox_answer(READ, {"repository": "owner/b", "count": {"lines": 1, "steps": 0}, "unread_items": []}),
            "malformed",
            id="a-repository-given-as-a-count",
        ),
        pytest.param(inbox_answer(READ, unreadable=[unreadable(None)]), "unnamed_checkout", id="an-unnamed-checkout"),
        pytest.param(inbox_answer(without(READ, "unread_items")), "aco_too_old", id="an-aco-without-unread-items"),
        pytest.param(inbox_answer(without(READ, "steps")), "aco_too_old", id="an-aco-without-steps"),
        pytest.param(
            inbox_answer(repository_read("owner/a", steps=(without(step_row(7), "number"),))),
            "malformed",
            id="a-step-without-a-number",
        ),
        pytest.param(
            inbox_answer(repository_read("owner/a", steps=({**step_row(7), "number": "7"},))),
            "malformed",
            id="a-step-whose-number-is-no-integer",
        ),
        pytest.param(inbox_answer(UNAVAILABLE), "no_repository", id="every-repository-unavailable"),
        pytest.param(inbox_answer(), "no_repository", id="no-repository"),
    ],
)
def test_an_answer_that_cannot_be_reported_stops_the_sweep(answer: object, code: str) -> None:
    assert inbox_of(answer) == Stopped(code)


def one_over_the_lines() -> dict[str, object]:
    return inbox_answer(repository_read("owner/a", item_row(7, *[card_line()] * (MOST_ENTRIES + 1))))


def one_over_the_repositories_read() -> dict[str, object]:
    return inbox_answer(*[repository_read(f"owner/{number}") for number in range(MOST_ENTRIES + 1)])


def one_over_what_can_become_incomplete() -> dict[str, object]:
    # One unavailable repository, half the list as unread items and the rest as items with a line.
    half = MOST_ENTRIES // 2
    rows = [item_row(number, card_line()) for number in range(1, half + 1)]
    unread = range(MOST_ENTRIES, MOST_ENTRIES + half)
    return inbox_answer(repository_read("owner/a", *rows, unread=unread), UNAVAILABLE)


def one_over_the_steps() -> dict[str, object]:
    return inbox_answer(repository_read("owner/a", steps=[step_row(7)] * (MOST_ENTRIES + 1)))


def one_over_with_the_items_of_the_steps() -> dict[str, object]:
    # Half the list as items with a line and the rest, and one more, as items with a step alone.
    half = MOST_ENTRIES // 2
    rows = [item_row(number, card_line()) for number in range(1, half + 1)]
    steps = [step_row(number) for number in range(half + 1, MOST_ENTRIES + 2)]
    return inbox_answer(repository_read("owner/a", *rows, steps=steps))


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(one_over_the_lines(), id="lines"),
        pytest.param(one_over_the_steps(), id="steps"),
        pytest.param(one_over_with_the_items_of_the_steps(), id="items-of-steps-that-can-become-incomplete"),
        pytest.param(one_over_the_repositories_read(), id="repositories-read"),
        pytest.param(one_over_what_can_become_incomplete(), id="entries-that-are-or-can-become-incomplete"),
    ],
)
def test_one_more_than_the_largest_list_stops_the_sweep_with_the_count(answer: Mapping[str, object]) -> None:
    assert inbox_of(answer) == Stopped("too_many", MOST_ENTRIES + 1)


def test_an_item_that_is_unread_or_has_a_step_beside_its_line_counts_once() -> None:
    rows = [item_row(number, card_line()) for number in range(1, MOST_ENTRIES + 1)]

    inbox = inbox_of(inbox_answer(repository_read("owner/a", *rows, unread=[1], steps=(step_row(2),))))

    assert isinstance(inbox, Inbox)
    assert len(inbox.lines) == MOST_ENTRIES
