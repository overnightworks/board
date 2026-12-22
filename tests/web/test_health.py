from typing import TYPE_CHECKING

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from board.web.health import HEALTH_PATH, LIVE_PATH, serve_health
from tests.support.readiness import the_database_answers, the_database_does_not_answer

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

pytestmark = pytest.mark.integration


def health_client(database_answers: Callable[[], Awaitable[bool]]) -> TestClient:
    app = FastAPI()
    serve_health(app, database_answers, lambda: True)
    return TestClient(app, follow_redirects=False)


@pytest.mark.parametrize(
    ("database_answers", "status_code"),
    [
        pytest.param(the_database_answers, 200, id="ready-while-the-database-answers"),
        pytest.param(the_database_does_not_answer, 503, id="unavailable-while-the-database-does-not-answer"),
    ],
)
def test_the_health_path_answers_for_the_database(
    database_answers: Callable[[], Awaitable[bool]], status_code: int
) -> None:
    response = health_client(database_answers).get(HEALTH_PATH)

    assert response.status_code == status_code


def test_the_live_path_never_asks_the_readiness_check() -> None:
    async def check_that_must_not_run() -> bool:
        raise AssertionError

    response = health_client(check_that_must_not_run).get(LIVE_PATH)

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(
    ("database_answers", "method", "path"),
    [
        pytest.param(the_database_does_not_answer, "HEAD", LIVE_PATH, id="live-head-answers-without-a-405"),
        pytest.param(
            the_database_does_not_answer,
            "HEAD",
            LIVE_PATH + "/",
            id="live-head-with-a-slash-answers-without-a-redirect",
        ),
        pytest.param(
            the_database_does_not_answer, "GET", LIVE_PATH + "/", id="live-get-with-a-slash-answers-without-a-redirect"
        ),
        pytest.param(the_database_answers, "HEAD", HEALTH_PATH, id="health-head-answers-without-a-405"),
        pytest.param(
            the_database_answers, "HEAD", HEALTH_PATH + "/", id="health-head-with-a-slash-answers-without-a-redirect"
        ),
        pytest.param(
            the_database_answers, "GET", HEALTH_PATH + "/", id="health-get-with-a-slash-answers-without-a-redirect"
        ),
    ],
)
def test_a_health_path_answers_a_probe_that_adds_a_slash_or_asks_by_head(
    database_answers: Callable[[], Awaitable[bool]], method: str, path: str
) -> None:
    response = health_client(database_answers).request(method, path)

    assert response.status_code == 200
