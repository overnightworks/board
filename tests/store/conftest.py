from typing import TYPE_CHECKING

import pytest

from board.config.settings import read_database_settings
from board.store.postgres import database_engine

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy import Engine

    from tests.support.scratch_database import ScratchDatabase


@pytest.fixture
def engine(migrated_database: ScratchDatabase) -> Iterator[Engine]:
    with database_engine(read_database_settings()) as engine:
        yield engine
