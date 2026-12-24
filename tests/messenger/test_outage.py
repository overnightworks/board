"""What a failed round means to the messenger: an outage it waits out, logged once per code, or its end."""

from http import HTTPStatus

import pytest
from agents.member_outcomes import (
    INVALID_ANSWER_CODE,
    LISTEN_NOT_HONORED_CODE,
    UNSUPPORTED_VERSION_CODE,
    CallFailure,
    StatusFailure,
    TokenStatusFailure,
    Unreachable,
    UnusableAnswer,
    jsonrpc_code,
    status_code,
)
from anyio import BrokenResourceError, ClosedResourceError
from logline.testing import captured
from mcp_types import INTERNAL_ERROR, INVALID_PARAMS

from board.messenger.outage import MessengerEndedError, Outage, is_about_one_call
from tests.support.messenger import MESSENGER_LOGGER, told

pytestmark = pytest.mark.integration

NO_ANSWER = Unreachable("the app did not answer")
REALM = "the realm's token endpoint"


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(NO_ANSWER, id="no-answer"),
        pytest.param(BrokenResourceError(), id="a-late-answer-on-a-broken-stream"),
        pytest.param(ClosedResourceError(), id="a-late-answer-on-a-closed-stream"),
        pytest.param(StatusFailure(HTTPStatus.UNAUTHORIZED), id="board-refuses-the-token"),
        pytest.param(StatusFailure(HTTPStatus.NOT_FOUND), id="not-found"),
        pytest.param(StatusFailure(HTTPStatus.REQUEST_TIMEOUT), id="request-timeout"),
        pytest.param(StatusFailure(HTTPStatus.TOO_MANY_REQUESTS), id="too-many-requests"),
        pytest.param(StatusFailure(HTTPStatus.INTERNAL_SERVER_ERROR), id="server-error"),
        pytest.param(StatusFailure(HTTPStatus.BAD_GATEWAY), id="bad-gateway"),
        pytest.param(StatusFailure(HTTPStatus.SERVICE_UNAVAILABLE), id="unavailable"),
        pytest.param(TokenStatusFailure(HTTPStatus.SERVICE_UNAVAILABLE), id="the-realm-is-unavailable"),
        pytest.param(TokenStatusFailure(HTTPStatus.NOT_FOUND), id="the-realm-is-not-found"),
        pytest.param(UnusableAnswer(jsonrpc_code(INTERNAL_ERROR)), id="a-store-failed-inside-a-call"),
        pytest.param(UnusableAnswer(LISTEN_NOT_HONORED_CODE), id="board-ends-its-listens"),
    ],
)
def test_an_outage_is_waited_out(failure: Exception) -> None:
    assert Outage().next_wait([failure]) > 0


@pytest.mark.parametrize(
    ("failure", "peer", "code"),
    [
        pytest.param(TokenStatusFailure(HTTPStatus.UNAUTHORIZED), REALM, "http_401", id="the-realm-refuses-the-client"),
        pytest.param(TokenStatusFailure(HTTPStatus.BAD_REQUEST), REALM, "http_400", id="the-realm-refuses-the-grant"),
        pytest.param(StatusFailure(HTTPStatus.BAD_REQUEST), "Board", "http_400", id="board-refuses-the-request"),
        pytest.param(StatusFailure(HTTPStatus.FORBIDDEN), "Board", "http_403", id="board-refuses-the-account"),
        pytest.param(UnusableAnswer(status_code(HTTPStatus.FOUND)), "Board", "http_302", id="a-redirect"),
        pytest.param(UnusableAnswer(UNSUPPORTED_VERSION_CODE), "Board", "unsupported_version", id="no-shared-revision"),
        pytest.param(UnusableAnswer(INVALID_ANSWER_CODE), "Board", "invalid_answer", id="an-unusable-answer"),
        pytest.param(
            UnusableAnswer(jsonrpc_code(INVALID_PARAMS)), "Board", "jsonrpc_-32602", id="another-protocol-error"
        ),
    ],
)
def test_any_other_failure_ends_the_messenger_with_a_line_that_names_who_failed_and_how(
    failure: Exception, peer: str, code: str
) -> None:
    outage = Outage()

    with pytest.raises(MessengerEndedError, match=f"to {peer} failed with {code}"):
        outage.next_wait([failure])


def test_the_waits_grow_to_at_most_thirty_seconds_and_start_short_again_after_the_outage() -> None:
    outage = Outage()

    waits = [outage.next_wait([NO_ANSWER]) for _ in range(12)]
    outage.over()

    assert waits == sorted(waits)
    assert waits[0] < waits[-1] == waits[-2] <= 30
    assert outage.next_wait([NO_ANSWER]) == waits[0]


def test_the_log_names_the_code_when_the_waiting_starts_and_when_it_changes_and_says_when_it_is_over() -> None:
    outage = Outage()

    with captured("board-messenger") as lines:
        outage.over()
        outage.next_wait([NO_ANSWER])
        outage.next_wait([NO_ANSWER])
        outage.next_wait([StatusFailure(HTTPStatus.SERVICE_UNAVAILABLE)])
        outage.over()
        outage.over()

    assert told(lines, MESSENGER_LOGGER) == [
        ("messenger.waiting", "network"),
        ("messenger.waiting", "http_503"),
        ("messenger.resumed", None),
    ]


def test_of_several_failures_one_that_ends_the_messenger_decides() -> None:
    outage = Outage()
    failures = [NO_ANSWER, StatusFailure(HTTPStatus.FORBIDDEN)]

    with pytest.raises(MessengerEndedError, match="http_403"):
        outage.next_wait(failures)


def test_of_several_outages_the_first_names_the_code() -> None:
    with captured("board-messenger") as lines:
        Outage().next_wait([StatusFailure(HTTPStatus.BAD_GATEWAY), NO_ANSWER])

    assert [line["code"] for line in lines.events("messenger.waiting")] == ["http_502"]


@pytest.mark.parametrize(
    ("failure", "about_one_call"),
    [
        pytest.param(UnusableAnswer(jsonrpc_code(INTERNAL_ERROR)), True, id="a-store-that-failed-inside-the-call"),
        pytest.param(UnusableAnswer(INVALID_ANSWER_CODE), True, id="an-unusable-answer"),
        pytest.param(StatusFailure(HTTPStatus.REQUEST_ENTITY_TOO_LARGE), True, id="a-call-too-large-for-the-front"),
        pytest.param(NO_ANSWER, False, id="no-answer"),
        pytest.param(StatusFailure(HTTPStatus.UNAUTHORIZED), False, id="a-refused-token"),
        pytest.param(StatusFailure(HTTPStatus.BAD_GATEWAY), False, id="bad-gateway"),
    ],
)
def test_a_failure_that_says_something_of_one_call_alone_is_told_apart_from_one_of_the_way_to_board(
    failure: CallFailure, *, about_one_call: bool
) -> None:
    assert is_about_one_call(failure) is about_one_call
