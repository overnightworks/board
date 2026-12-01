import asyncio
import time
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
ANSWER_MARGIN_SECONDS = 1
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
        with database_engine(read_database_settings()) as engine:
            yield DatabaseReadiness(engine), proxy


def test_a_database_that_stalls_after_it_answered_does_not_answer_within_a_bounded_wait(
    readiness_behind_proxy: tuple[DatabaseReadiness, StallableProxy],
) -> None:
    readiness, proxy = readiness_behind_proxy

    async def probe_the_stalled_database() -> tuple[bool, bool]:
        before = await readiness()
        proxy.stall()
        return before, await asyncio.wait_for(readiness(), ANSWER_WITHIN_SECONDS)

    assert asyncio.run(probe_the_stalled_database()) == (True, False)


def test_a_database_that_stalls_between_login_and_query_is_answered_not_ready_at_the_deadline(
    readiness_behind_proxy: tuple[DatabaseReadiness, StallableProxy],
) -> None:
    readiness, proxy = readiness_behind_proxy
    proxy.stall_on(b"SELECT 1")

    async def time_the_probe() -> tuple[bool, float]:
        started = time.monotonic()
        return await readiness(), time.monotonic() - started

    answer, seconds = asyncio.run(time_the_probe())

    assert answer is False
    assert seconds < DATABASE_CHECK_DEADLINE_SECONDS + ANSWER_MARGIN_SECONDS


def test_probes_at_once_on_a_stalled_database_open_one_connection_between_them(
    readiness_behind_proxy: tuple[DatabaseReadiness, StallableProxy],
) -> None:
    readiness, proxy = readiness_behind_proxy
    proxy.stall()

    async def probe_at_once() -> list[bool]:
        return await asyncio.wait_for(
            asyncio.gather(*(readiness() for _ in range(CONCURRENT_PROBES))), ANSWER_WITHIN_SECONDS
        )

    assert asyncio.run(probe_at_once()) == [False] * CONCURRENT_PROBES
    assert proxy.connections_accepted == 1


def test_a_connection_that_went_silent_does_not_keep_the_next_probe_from_a_fresh_one(
    readiness_behind_proxy: tuple[DatabaseReadiness, StallableProxy],
) -> None:
    readiness, proxy = readiness_behind_proxy

    async def probe_after_the_connection_went_silent() -> bool:
        assert await readiness() is True
        proxy.silence_open_connections()
        return await asyncio.wait_for(readiness(), ANSWER_WITHIN_SECONDS)

    assert asyncio.run(probe_after_the_connection_went_silent()) is True
