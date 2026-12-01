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


def test_the_health_path_is_public_and_never_redirects() -> None:
    response = health_client(database_answers=True).get(HEALTH_PATH)

    assert response.is_redirect is False
    assert response.headers.get("location") is None
