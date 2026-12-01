import json
from typing import TYPE_CHECKING

import logline
import logline.testing
from fastapi.testclient import TestClient

from board.host.app import create_app
from board.web.page_build import PageBuild
from tests.support.readiness import the_database_answers

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_a_request_writes_one_request_line(build_directory: Path, capsys: pytest.CaptureFixture[str]) -> None:
    client = TestClient(create_app(PageBuild.load(build_directory), the_database_answers))
    capsys.readouterr()

    with logline.testing.configured("board"):
        client.get("/")

    records = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    assert [record["event"] for record in records].count(logline.REQUEST_EVENT) == 1
