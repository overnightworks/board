"""An agent's report of what still waits, at Board's `/mcp` composed by `board serve` over a migrated database, and what
meets such a report: the people erase of the agent's owner and the send-away of the agent."""

from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from typing import TYPE_CHECKING

import pytest

from tests.support.calling import (
    AGENT_NAME,
    OWNER,
    VIEWER,
    ServedCentre,
    everyone_agrees,
    serve_the_centre,
    the_seats_hold,
)
from tests.support.mcp import AGENT_SUBJECT
from tests.support.people import seat_account
from tests.support.waiting import WAIT_SECONDS, wait_for

if TYPE_CHECKING:
    from collections.abc import Callable
    from concurrent.futures import Future
    from pathlib import Path

    from httpx2 import Response
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("logging_restored", "sign_in_settings", "people_client"),
]

# What a keeping write holds of the agent's seat until it commits.
HOLD_THE_SEAT_AS_A_KEEPING_WRITE = "SELECT account_id FROM centre_seats FOR KEY SHARE"


def while_the_write_runs(database: ScratchDatabase, send_away: Callable[[], Response]) -> Response:
    """The answer to a send-away that meets a keeping write which commits while the send-away waits for it."""
    with ThreadPoolExecutor(max_workers=1) as pool:
        with database.connect() as write, write.transaction():
            write.execute(HOLD_THE_SEAT_AS_A_KEEPING_WRITE)
            answer: Future[Response] = pool.submit(send_away)
            wait_for(lambda: database.waiting_for_a_lock() == 1)
        return answer.result(WAIT_SECONDS)


def past_the_lock_timeout(database: ScratchDatabase, send_away: Callable[[], Response]) -> Response:
    """The answer to a send-away that meets a keeping write which outlasts the store's lock timeout."""
    with database.connect() as write, write.transaction():
        write.execute(HOLD_THE_SEAT_AS_A_KEEPING_WRITE)
        return send_away()


@pytest.mark.parametrize(
    ("meeting", "status", "seated"),
    [
        pytest.param(while_the_write_runs, HTTPStatus.OK, [], id="waits-for-the-write-and-ends-the-stay"),
        pytest.param(
            past_the_lock_timeout,
            HTTPStatus.CONFLICT,
            [AGENT_SUBJECT],
            id="past-the-lock-timeout-answers-try-again-and-the-seat-stands",
        ),
    ],
)
def test_a_send_away_that_meets_a_keeping_write(
    migrated_database: ScratchDatabase,
    build_directory: Path,
    issuer: FakeIssuer,
    mcp_url: str,
    meeting: Callable[[ScratchDatabase, Callable[[], Response]], Response],
    status: HTTPStatus,
    seated: list[str],
) -> None:
    def send_away(centre: ServedCentre) -> None:
        seat_account(AGENT_SUBJECT, owner=OWNER, name=AGENT_NAME, admitted=(VIEWER, OWNER))
        # The page's fetch sets no limit; the client's own is as short as the store's lock timeout.
        centre.viewer.timeout = WAIT_SECONDS

        answer = meeting(migrated_database, centre.send_away)

        assert (answer.status_code, list(the_seats_hold())) == (status, seated)
        assert status == HTTPStatus.OK or answer.json() == {"refusal": "try-again"}

    serve_the_centre(migrated_database, build_directory, issuer, mcp_url, send_away, **everyone_agrees(VIEWER, OWNER))
