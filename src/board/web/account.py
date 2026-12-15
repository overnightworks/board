"""The signed-in account's own address: who it is, whether it administers, and where the realm's account console is."""

from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from webauth.admission import AppRole
from webauth.dependencies import current_user
from webauth.ports import AuthenticatedUser

if TYPE_CHECKING:
    from fastapi import FastAPI

ACCOUNT_PATH = "/api/account"


class AccountAnswer(BaseModel):
    username: str
    role: AppRole
    account_console_url: str


router = APIRouter()


@router.get(ACCOUNT_PATH)
def account(request: Request, user: Annotated[AuthenticatedUser, Depends(current_user)]) -> AccountAnswer:
    account_console_url: str = request.app.state.account_console_url
    return AccountAnswer(
        username=user.username,
        role=AppRole(user.role),
        account_console_url=account_console_url,
    )


def install_account(app: FastAPI, bound_issuer: str) -> None:
    """Puts the realm's account console, `{bound_issuer}/account`, on `app` for the route to answer."""
    app.state.account_console_url = f"{bound_issuer}/account"


def serve_account(app: FastAPI) -> None:
    """Adds the account's address. The session gate answers 401 to a call without a session before it runs."""
    app.include_router(router)
