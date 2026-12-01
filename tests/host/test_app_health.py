from functools import partial
from typing import TYPE_CHECKING

from fastapi.testclient import TestClient

from board.config.settings import read_database_settings
from board.host.app import create_app
from board.store.postgres import database_answers, database_engine
from board.web.page_build import PageBuild

if TYPE_CHECKING:
    from pathlib import Path


def test_the_health_path_is_unavailable_while_the_database_does_not_answer(
    unreachable_database_url: str, build_directory: Path
) -> None:
    with database_engine(read_database_settings()) as engine:
        client = TestClient(create_app(PageBuild.load(build_directory), partial(database_answers, engine)))

        response = client.get("/health", follow_redirects=False)

    assert response.status_code == 503
