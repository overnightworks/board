from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest

from board.config.settings import read_database_settings, setting_name
from board.store.postgres import DATABASE_CONNECT_TIMEOUT_SECONDS, database_answers, database_engine
from tests.support.loopback import LOOPBACK_HOST
from tests.support.stallable_proxy import stallable_proxy

if TYPE_CHECKING:
    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

ANSWER_WITHIN_SECONDS = DATABASE_CONNECT_TIMEOUT_SECONDS + 10


def test_a_database_that_stalls_after_it_answered_does_not_answer_within_the_connect_timeout(
    empty_database: ScratchDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    server = urlsplit(empty_database.url)
    assert server.hostname is not None
    assert server.port is not None
    with ThreadPoolExecutor(max_workers=1) as checks, stallable_proxy((server.hostname, server.port)) as proxy:
        monkeypatch.setenv(
            setting_name("database_url"),
            server._replace(netloc=f"{server.username}@{LOOPBACK_HOST}:{proxy.port}").geturl(),
        )
        with database_engine(read_database_settings()) as engine:
            assert database_answers(engine) is True
            proxy.stall()

            answers = checks.submit(database_answers, engine).result(timeout=ANSWER_WITHIN_SECONDS)

    assert answers is False
