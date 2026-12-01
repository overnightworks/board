from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import pytest

from board.config.settings import read_database_settings, setting_name
from board.store.postgres import DATABASE_CHECK_DEADLINE_SECONDS, DatabaseReadiness, database_engine
from tests.support.loopback import LOOPBACK_HOST
from tests.support.stallable_proxy import StallableProxy, stallable_proxy

if TYPE_CHECKING:
    from collections.abc import Generator

    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.integration

ANSWER_WITHIN_SECONDS = DATABASE_CHECK_DEADLINE_SECONDS + 3
CONCURRENT_PROBES = 20


@pytest.fixture
def readiness_behind_proxy(
    empty_database: ScratchDatabase, monkeypatch: pytest.MonkeyPatch
) -> Generator[tuple[DatabaseReadiness, StallableProxy]]:
    server = urlsplit(empty_database.url)
    assert server.hostname is not None
    assert server.port is not None
    with stallable_proxy((server.hostname, server.port)) as proxy:
        monkeypatch.setenv(
            setting_name("database_url"),
            server._replace(netloc=f"{server.username}@{LOOPBACK_HOST}:{proxy.port}").geturl(),
        )
        with database_engine(read_database_settings()) as engine, closing(DatabaseReadiness(engine)) as readiness:
            yield readiness, proxy


def test_a_database_that_stalls_after_it_answered_does_not_answer_within_the_connect_timeout(
    readiness_behind_proxy: tuple[DatabaseReadiness, StallableProxy],
) -> None:
    readiness, proxy = readiness_behind_proxy
    assert readiness() is True
    proxy.stall()

    with ThreadPoolExecutor(max_workers=1) as probes:
        answers = probes.submit(readiness).result(timeout=ANSWER_WITHIN_SECONDS)

    assert answers is False


def test_probes_at_once_on_a_stalled_database_open_one_connection(
    readiness_behind_proxy: tuple[DatabaseReadiness, StallableProxy],
) -> None:
    readiness, proxy = readiness_behind_proxy
    assert readiness() is True
    proxy.stall()
    connections_before = proxy.connections_accepted

    with ThreadPoolExecutor(max_workers=CONCURRENT_PROBES) as probes:
        answers = [probes.submit(readiness) for _ in range(CONCURRENT_PROBES)]
        results = [answer.result(timeout=ANSWER_WITHIN_SECONDS) for answer in answers]

    assert results == [False] * CONCURRENT_PROBES
    assert proxy.connections_accepted - connections_before <= 1
