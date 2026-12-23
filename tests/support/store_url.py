"""The URL or name of a store the integration tests run against, which `scripts/test_stores.sh` provides in an
environment variable."""

import os
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Mapping


def store_url(variable: str, store: str, environment: Mapping[str, str] = os.environ) -> str:
    """The URL the variable `variable` of `environment` holds for `store`; the run fails when it is not set."""
    url = environment.get(variable)
    if url is None:
        pytest.fail(f"{variable} names the {store} these tests run against (scripts/test_stores.sh sets it)")
    return url
