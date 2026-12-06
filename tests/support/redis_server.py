"""The Redis the integration tests run against."""

import os

import pytest

REDIS_URL_VARIABLE = "BOARD_TEST_REDIS_URL"


def redis_server_url() -> str:
    url = os.environ.get(REDIS_URL_VARIABLE)
    if url is None:
        pytest.fail(f"{REDIS_URL_VARIABLE} names the Redis these tests run against (scripts/test_stores.sh sets it)")
    return url
