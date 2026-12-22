"""The signed-in account's own address: who it is, whether it administers, and where the realm's account console is."""

from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from webauth.admission import AppRole
from webauth.dependencies import current_user
from webauth.ports import AuthenticatedUser

from board.web.api_prefix import API_PREFIX
from board.web.installed import installed_on_app

if TYPE_CHECKING:
    from fastapi import FastAPI

ACCOUNT_PATH = f"{API_PREFIX}account"
ACCOUNT_CONSOLE_STATE = "account_console_url"


class AccountAnswer(BaseModel):
    username: str
    role: AppRole
    account_console_url: str


router = APIRouter()


@router.get(ACCOUNT_PATH)
def account(request: Request, user: Annotated[AuthenticatedUser, Depends(current_user)]) -> AccountAnswer:
    return AccountAnswer(
        username=user.username,
        role=AppRole(user.role),
        account_console_url=account_console_address(request),
    )


def account_console_address(request: Request) -> str:
    """The console address installed on the app that serves `request`. Raises `RuntimeError` for an app without it."""
    return installed_on_app(request, ACCOUNT_CONSOLE_STATE, str, "install_account")


def install_account(app: FastAPI, bound_issuer: str) -> None:
    """Puts the realm's account console, `{bound_issuer}/account`, on `app` for the route to answer."""
    setattr(app.state, ACCOUNT_CONSOLE_STATE, f"{bound_issuer}/account")


def serve_account(app: FastAPI) -> None:
    """Adds the account's address. The session gate answers 401 to a call without a session before it runs."""
    app.include_router(router)
