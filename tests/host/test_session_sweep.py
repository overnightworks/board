import logging
import threading
from datetime import UTC, datetime, timedelta
from itertools import count

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from webauth.ports import StoreUnavailableError

from board.host.session_sweep import sweeping_while_serving
from tests.support.waiting import WAIT_SECONDS

pytestmark = pytest.mark.integration

SHORT_INTERVAL_SECONDS = 0.01


@pytest.mark.parametrize(
    "failure",
    [StoreUnavailableError("the store is out"), RuntimeError("an unexpected failure")],
    ids=["store", "other"],
)
def test_a_sweep_that_fails_is_logged_and_run_again_with_the_time_the_clock_reads_then(
    failure: Exception, caplog: pytest.LogCaptureFixture
) -> None:
    first_reading = datetime(2000, 1, 1, tzinfo=UTC)
    readings = (first_reading + timedelta(days=day) for day in count())
    runs: list[datetime] = []
    swept_again = threading.Event()

    def sweep(now: datetime) -> int:
        runs.append(now)
        if len(runs) == 1:
            raise failure
        swept_again.set()
        return 3

    lifespan = sweeping_while_serving(sweep, lambda: next(readings), SHORT_INTERVAL_SECONDS)
    with caplog.at_level(logging.INFO), TestClient(FastAPI(lifespan=lifespan)):
        assert swept_again.wait(WAIT_SECONDS)

    assert runs[:2] == [first_reading, first_reading + timedelta(days=1)]
    assert any(record.levelno == logging.ERROR for record in caplog.records)
