"""The account route's reader of the console address installed on the app."""

import pytest
from fastapi import FastAPI
from starlette.requests import Request

from board.web.account import account_console_address

pytestmark = pytest.mark.integration


def test_an_app_without_an_account_console_fails_loud() -> None:
    request = Request({"type": "http", "app": FastAPI()})

    with pytest.raises(RuntimeError, match="install_account"):
        account_console_address(request)
