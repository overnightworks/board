import logging
import threading
from typing import TYPE_CHECKING

from fastapi import FastAPI
from fastapi.testclient import TestClient
from webauth.ports import StoreUnavailableError

from board.host import session_sweep
from board.host.session_sweep import sweeping_while_serving

if TYPE_CHECKING:
    from datetime import datetime

    import pytest

WAIT_SECONDS = 20


def test_a_sweep_that_hits_a_store_error_is_logged_and_run_again_at_the_next_interval(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(session_sweep, "SESSION_SWEEP_INTERVAL_SECONDS", 0)
    runs: list[datetime] = []
    swept_twice = threading.Event()

    def sweep(now: datetime) -> int:
        runs.append(now)
        if len(runs) == 1:
            raise StoreUnavailableError("the store is out")
        swept_twice.set()
        return 3

    with caplog.at_level(logging.INFO), TestClient(FastAPI(lifespan=sweeping_while_serving(sweep))):
        assert swept_twice.wait(WAIT_SECONDS)

    messages = [record.getMessage() for record in caplog.records if record.name == session_sweep.__name__]
    assert all(run.tzinfo is not None for run in runs)
    assert messages[0] == "session.sweep.failed"
    assert "session.sweep.done" in messages
