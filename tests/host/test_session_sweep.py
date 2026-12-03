import logging
import threading
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.testclient import TestClient
from webauth.ports import StoreUnavailableError

from board.host.session_sweep import sweeping_while_serving

if TYPE_CHECKING:
    from datetime import datetime

    import pytest

WAIT_SECONDS = 20
SHORT_INTERVAL_SECONDS = 0.01


def test_a_sweep_that_hits_a_store_error_is_logged_and_run_again_at_the_next_interval(
    caplog: pytest.LogCaptureFixture,
) -> None:
    runs: list[datetime] = []
    swept_again = threading.Event()

    def sweep(now: datetime) -> int:
        runs.append(now)
        if len(runs) == 1:
            raise StoreUnavailableError("the store is out")
        swept_again.set()
        return 3

    lifespan = sweeping_while_serving(sweep, SHORT_INTERVAL_SECONDS)
    with caplog.at_level(logging.INFO), TestClient(FastAPI(lifespan=lifespan)):
        assert swept_again.wait(WAIT_SECONDS)

    assert all(run.tzinfo is not None for run in runs)
    assert any(record.levelno == logging.ERROR for record in caplog.records)
