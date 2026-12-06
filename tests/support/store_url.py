"""The URL of a store the integration tests run against, which `scripts/test_stores.sh` provides in an environment
variable."""

import os

import pytest


def store_url(variable: str, store: str) -> str:
    """The URL the environment variable `variable` holds for `store`; the run fails when it is not set."""
    url = os.environ.get(variable)
    if url is None:
        pytest.fail(f"{variable} names the {store} these tests run against (scripts/test_stores.sh sets it)")
    return url
