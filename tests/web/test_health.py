import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from board.web.health import HEALTH_PATH, serve_health


def health_client(*, database_answers: bool) -> TestClient:
    app = FastAPI()
    serve_health(app, lambda: database_answers)
    return TestClient(app, follow_redirects=False)


@pytest.mark.parametrize(
    ("database_answers", "status_code"),
    [
        pytest.param(True, 200, id="ready-while-the-database-answers"),
        pytest.param(False, 503, id="unavailable-while-the-database-does-not-answer"),
    ],
)
def test_the_health_path_answers_for_the_database(*, database_answers: bool, status_code: int) -> None:
    response = health_client(database_answers=database_answers).get(HEALTH_PATH)

    assert response.status_code == status_code


@pytest.mark.parametrize(
    ("method", "path"),
    [
        pytest.param("HEAD", HEALTH_PATH, id="head-answers-without-a-405"),
        pytest.param("HEAD", HEALTH_PATH + "/", id="head-with-a-slash-answers-without-a-redirect"),
        pytest.param("GET", HEALTH_PATH + "/", id="get-with-a-slash-answers-without-a-redirect"),
    ],
)
def test_the_health_path_answers_a_probe_that_adds_a_slash_or_asks_by_head(method: str, path: str) -> None:
    response = health_client(database_answers=True).request(method, path)

    assert response.status_code == 200
