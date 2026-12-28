"""A printed step of aco as the report sends it: under the record's keys, cut to what the served `report_waiting`
declares for a step, what is not sent and under which code, and the size the sent steps stay within."""

from typing import TYPE_CHECKING, NoReturn, cast

import httpx2
import pytest
from agents.turn import MAX_EVENT_BYTES

from board.messenger.inbox import Inbox, inbox_of
from board.messenger.steps import Steps, UnsentStep, declared_step, steps_of
from board.tool_contract import MOST_ENTRIES, STEPS_ARGUMENT
from board.web.report import report_tool
from tests.support.aco_stand_in import inbox_answer, repository_read, step_row, without

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from agents.tools import ToolDeclaration
    from agents.turn import JsonObject

pytestmark = pytest.mark.integration

_MOST_SENT_BYTES = MAX_EVENT_BYTES // 2
# One character of four bytes in UTF-8.
_FOUR_BYTES = "\U0001f600"


async def _never_reached(**_given: object) -> NoReturn:
    raise AssertionError("no report reaches Board here")


def _never_asked_the_time() -> NoReturn:
    raise AssertionError("no report reaches Board here")


def the_served_report() -> ToolDeclaration:
    """`report_waiting` as Board's server declares it."""
    return report_tool(_never_reached, _never_asked_the_time).declaration


def with_the_parameters(tool: ToolDeclaration, parameters: Mapping[str, object]) -> ToolDeclaration:
    return tool.model_copy(update={"parameters": parameters, "facts": None})


def a_report_whose_step_declares(*dropped: str) -> ToolDeclaration:
    """The served `report_waiting` whose step declares none of `dropped`."""
    tool = the_served_report()
    parameters = cast("dict[str, dict[str, dict[str, dict[str, JsonObject]]]]", tool.model_dump()["parameters"])
    properties = parameters["properties"][STEPS_ARGUMENT]["items"]["properties"]
    for name in dropped:
        del properties[name]
    return with_the_parameters(tool, parameters)


def a_report_without(argument: str) -> ToolDeclaration:
    tool = the_served_report()
    properties = {key: value for key, value in tool.parameters["properties"].items() if key != argument}
    return with_the_parameters(tool, {**tool.parameters, "properties": properties})


def a_report_whose_steps_name_no_key() -> ToolDeclaration:
    tool = the_served_report()
    properties = {**tool.parameters["properties"], STEPS_ARGUMENT: {"type": "array", "items": {"type": "object"}}}
    return with_the_parameters(tool, {**tool.parameters, "properties": properties})


def sent_of(*rows: Mapping[str, object], tool: ToolDeclaration | None = None) -> Steps:
    """What is sent of the steps `rows` as aco prints them for `owner/a`."""
    inbox = inbox_of(inbox_answer(repository_read("owner/a", steps=rows)))
    assert isinstance(inbox, Inbox)
    steps = steps_of(inbox.steps, declared=declared_step([tool or the_served_report()]))
    assert steps is not None
    return steps


def body_bytes(steps: Sequence[object]) -> int:
    """The bytes the MCP client writes for `steps`."""
    return len(httpx2.Request("POST", "http://board.test/mcp", json=steps).read())


def test_a_printed_step_is_sent_under_the_records_keys_and_without_title_link_or_paste_kind() -> None:
    printed = step_row(7)

    steps = sent_of(printed)

    assert steps.sent == [
        {
            "repository": "owner/a",
            "item": 7,
            "step": printed["step"],
            "since": printed["since"],
            "asked_by": "a",
            "purpose": printed["purpose"],
            "paste": printed["paste"],
            "expected": printed["expected"],
        }
    ]
    assert steps.unsent == ()


def test_a_stored_asking_role_goes_with_its_step() -> None:
    [step] = sent_of({**step_row(7), "asked_by": "design"}).sent

    assert cast("JsonObject", step)["asked_by"] == "design"


def test_a_step_is_cut_to_the_keys_the_served_board_declares() -> None:
    [step] = sent_of(step_row(7), tool=a_report_whose_step_declares("expected", "purpose")).sent

    assert set(cast("JsonObject", step)) == {"repository", "item", "step", "since", "asked_by", "paste"}


@pytest.mark.parametrize(
    "tools",
    [
        pytest.param((), id="no-report-tool"),
        pytest.param((a_report_without(STEPS_ARGUMENT),), id="a-report-that-takes-no-steps"),
        pytest.param((a_report_whose_steps_name_no_key(),), id="steps-that-name-no-key"),
    ],
)
def test_to_a_board_that_declares_no_step_nothing_is_said_of_steps(tools: tuple[ToolDeclaration, ...]) -> None:
    inbox = inbox_of(inbox_answer(repository_read("owner/a", steps=(step_row(7),))))
    assert isinstance(inbox, Inbox)

    assert steps_of(inbox.steps, declared=declared_step(tools)) is None


@pytest.mark.parametrize(
    "printed",
    [
        pytest.param({**step_row(7), "step": " "}, id="a-blank-step"),
        pytest.param({**step_row(7), "paste": "make \u202esomething"}, id="a-bidi-override"),
        pytest.param({**step_row(7), "paste": "one\r\ntwo"}, id="a-carriage-return"),
        pytest.param({**step_row(7), "purpose": "a\u200bpurpose"}, id="a-zero-width-space"),
        pytest.param({**step_row(7), "paste": "x" * 2_001}, id="a-paste-over-its-bound"),
        pytest.param({**step_row(7), "expected": "x" * 1_001}, id="an-outcome-over-its-bound"),
        pytest.param({**step_row(7), "asked_by": "x" * 101}, id="a-role-over-its-bound"),
        pytest.param({**step_row(7), "since": "some day"}, id="a-day-that-is-none"),
        pytest.param({**step_row(7), "step": 7}, id="a-step-that-is-no-text"),
        pytest.param(without(step_row(7), "since"), id="no-day"),
        pytest.param(without(step_row(7), "expected"), id="no-outcome"),
    ],
)
def test_a_step_the_record_refuses_is_not_sent_and_the_others_are(printed: Mapping[str, object]) -> None:
    steps = sent_of(printed, step_row(8))

    assert [cast("JsonObject", step)["item"] for step in steps.sent] == [8]
    assert steps.unsent == (UnsentStep("owner/a", 7, "refused"),)


def test_a_second_step_of_one_item_is_not_sent_and_the_same_number_elsewhere_is() -> None:
    later = {**step_row(7), "step": "A made up later wait for the operator"}
    inbox = inbox_of(
        inbox_answer(
            repository_read("owner/a", steps=(step_row(7), later)),
            repository_read("owner/b", steps=(step_row(7),)),
        )
    )
    assert isinstance(inbox, Inbox)

    steps = steps_of(inbox.steps, declared=declared_step([the_served_report()]))

    assert steps is not None
    sent = [cast("JsonObject", step) for step in steps.sent]
    assert [(step["repository"], step["item"], step["step"]) for step in sent] == [
        ("owner/a", 7, step_row(7)["step"]),
        ("owner/b", 7, step_row(7)["step"]),
    ]
    assert steps.unsent == (UnsentStep("owner/a", 7, "refused"),)


def the_largest_step(number: int) -> dict[str, object]:
    return {
        **step_row(number),
        "step": _FOUR_BYTES * 500,
        "asked_by": _FOUR_BYTES * 100,
        "purpose": _FOUR_BYTES * 1_000,
        "paste": _FOUR_BYTES * 2_000,
        "expected": _FOUR_BYTES * 1_000,
    }


def test_the_steps_past_half_of_the_largest_body_are_not_sent() -> None:
    numbers = list(range(1, 41))

    steps = sent_of(*[the_largest_step(number) for number in numbers])

    sent = [cast("int", cast("JsonObject", step)["item"]) for step in steps.sent]
    assert [*sent, *[unsent.item for unsent in steps.unsent]] == numbers
    assert {unsent.code for unsent in steps.unsent} == {"too_large"}
    assert body_bytes(steps.sent) <= _MOST_SENT_BYTES
    assert body_bytes([*steps.sent, steps.sent[-1]]) > _MOST_SENT_BYTES


@pytest.mark.parametrize(
    "over",
    [pytest.param(0, id="to-the-byte-is-sent"), pytest.param(1, id="one-byte-more-is-not")],
)
def test_the_size_of_the_sent_steps_is_the_size_of_the_body_the_client_writes(over: int) -> None:
    rows = [{**step_row(number), "paste": "x" * 500} for number in range(1, MOST_ENTRIES + 1)]
    fitting = sent_of(*rows).sent
    last = len(fitting)
    room = _MOST_SENT_BYTES - body_bytes(fitting)
    rows[last - 1]["paste"] = "x" * (500 + room + over)

    steps = sent_of(*rows[:last])

    assert len(steps.sent) == last - over
    assert [unsent.code for unsent in steps.unsent] == ["too_large"] * over
    assert body_bytes(steps.sent) <= _MOST_SENT_BYTES
