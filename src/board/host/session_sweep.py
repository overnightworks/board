"""The sweep of expired sessions: webauth's gate refuses them, and they stay in the database until a sweep deletes
them. Every replica sweeps; two sweeps at once delete the same rows, which is harmless."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable
    from contextlib import AbstractAsyncContextManager
    from datetime import datetime

    from fastapi import FastAPI

logger = logging.getLogger(__name__)

SESSION_SWEEP_INTERVAL_SECONDS = 15 * 60

type Sweep = Callable[[datetime], int]
type Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


async def _sweep_forever(sweep: Sweep, now: Callable[[], datetime], interval_seconds: float) -> None:
    while True:
        try:
            deleted = await asyncio.to_thread(sweep, now())
        except Exception:
            logger.exception("session.sweep_failed")
        else:
            logger.info("session.swept", extra={"deleted": deleted})
        await asyncio.sleep(interval_seconds)


def sweeping_while_serving(sweep: Sweep, now: Callable[[], datetime], interval_seconds: float) -> Lifespan:
    """The app's lifespan that runs `sweep` with the time `now` reads at start and then every interval until the app
    stops. A sweep that fails is logged and tried again at the next run."""

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncGenerator[None]:
        task = asyncio.create_task(_sweep_forever(sweep, now, interval_seconds))
        try:
            yield
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    return lifespan
