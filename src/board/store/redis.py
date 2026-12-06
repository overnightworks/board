"""Board's Redis: the place store that keeps the front's listens, its wake channel and its members' leases, in the keys
of `board-agents`.
Nothing here is state to back up. Only this module imports `redis`."""

from typing import TYPE_CHECKING

from agents.mcp_server.redis_place_store import RedisPlaceStore
from redis.asyncio import from_url
from redis.asyncio.retry import Retry
from redis.backoff import ExponentialBackoff
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError

if TYPE_CHECKING:
    from agents.mcp_server import AgentPlaceStore

    from board.config.settings import RedisSettings

# The app's one key segment, its repository name.
KEY_PREFIX = "board"
SOCKET_TIMEOUT_SECONDS = 5
RETRY_ATTEMPTS = 3


def redis_place_store(settings: RedisSettings) -> AgentPlaceStore:
    """The place store on the Redis the settings name; the client connects on first use. It carries the timeouts and
    the `Retry` that agents' place store needs: without the timeouts a publish to a silent Redis waits for ever, and
    without the `Retry` the first read after a Redis restart can fail on a stale pooled connection."""
    client = from_url(
        settings.redis_url,
        retry=Retry(ExponentialBackoff(), RETRY_ATTEMPTS),
        retry_on_error=[RedisConnectionError, RedisTimeoutError],
        socket_timeout=SOCKET_TIMEOUT_SECONDS,
        socket_connect_timeout=SOCKET_TIMEOUT_SECONDS,
    )
    return RedisPlaceStore(client, key_prefix=KEY_PREFIX)
