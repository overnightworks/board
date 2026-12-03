"""The signed-in account's own address: who it is and whether it administers."""

from typing import TYPE_CHECKING, Annotated

from fastapi import Depends
from pydantic import BaseModel
from webauth.dependencies import current_user
from webauth.ports import AuthenticatedUser  # noqa: TC002  FastAPI reads the handler annotations at runtime

if TYPE_CHECKING:
    from fastapi import FastAPI

ACCOUNT_PATH = "/api/account"


class AccountAnswer(BaseModel):
    username: str
    # `admin` for an account in the realm's admin group, else `user`.
    role: str


def serve_account(app: FastAPI) -> None:
    """Adds the account's address. The session gate answers 401 to a call without a session before it runs."""

    def account(user: Annotated[AuthenticatedUser, Depends(current_user)]) -> AccountAnswer:
        return AccountAnswer(username=user.username, role=user.role)

    app.add_api_route(ACCOUNT_PATH, account, methods=["GET"], include_in_schema=False)
