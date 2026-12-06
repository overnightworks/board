"""The signed-in account's own address: who it is and whether it administers."""

from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, Depends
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


router = APIRouter()


@router.get(ACCOUNT_PATH)
def account(user: Annotated[AuthenticatedUser, Depends(current_user)]) -> AccountAnswer:
    return AccountAnswer(username=user.username, role=AppRole(user.role))


def serve_account(app: FastAPI) -> None:
    """Adds the account's address. The session gate answers 401 to a call without a session before it runs."""
    app.include_router(router)
