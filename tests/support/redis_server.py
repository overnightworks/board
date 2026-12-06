"""The Redis the integration tests run against."""

from tests.support.store_url import store_url

REDIS_URL_VARIABLE = "BOARD_TEST_REDIS_URL"


def redis_server_url() -> str:
    return store_url(REDIS_URL_VARIABLE, "Redis")
