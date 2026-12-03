"""The sweep of expired sessions: webauth's gate refuses them, and they stay in the database until a sweep deletes
them. Every replica sweeps; two sweeps at once delete the same rows, which is harmless."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from webauth.ports import StoreUnavailableError
from webauth.postgres import SessionStoreError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from contextlib import AbstractAsyncContextManager

    from fastapi import FastAPI

logger = logging.getLogger(__name__)

SESSION_SWEEP_INTERVAL_SECONDS = 15 * 60

type Sweep = Callable[[datetime], int]
type Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


async def _sweep_forever(sweep: Sweep) -> None:
    while True:
        try:
            deleted = await asyncio.to_thread(sweep, datetime.now(UTC))
        except StoreUnavailableError, SessionStoreError:
            logger.exception("session.sweep.failed")
        else:
            logger.info("session.sweep.done", extra={"deleted": deleted})
        await asyncio.sleep(SESSION_SWEEP_INTERVAL_SECONDS)


def sweeping_while_serving(sweep: Sweep) -> Lifespan:
    """The app's lifespan that runs `sweep` at start and then every interval until the app stops. A sweep that raises a
    store error is logged and tried again at the next run."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        task = asyncio.create_task(_sweep_forever(sweep))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return lifespan
