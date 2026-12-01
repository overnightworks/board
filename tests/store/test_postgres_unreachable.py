import asyncio

import pytest

from board.config.settings import read_database_settings
from board.store.postgres import DatabaseReadiness, database_engine

pytestmark = pytest.mark.integration


def test_a_database_nobody_listens_for_does_not_answer(unreachable_database_url: str) -> None:
    with database_engine(read_database_settings()) as engine:
        answers = asyncio.run(DatabaseReadiness(engine)())

    assert answers is False
