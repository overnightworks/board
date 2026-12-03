from typing import TYPE_CHECKING

import pytest

from tests.support.sign_in import ADMIN_GROUP, LOGIN_GROUP, composed_app, member_claims, sign_in

if TYPE_CHECKING:
    from pathlib import Path

    from webauth_testing import FakeIssuer

pytestmark = pytest.mark.usefixtures("sign_in_settings")


@pytest.mark.parametrize(
    ("groups", "role"),
    [
        pytest.param((LOGIN_GROUP,), "user", id="a-member"),
        pytest.param((LOGIN_GROUP, ADMIN_GROUP), "admin", id="a-member-of-the-admin-group"),
    ],
)
def test_the_account_answers_with_its_username_and_its_role(
    build_directory: Path, issuer: FakeIssuer, groups: tuple[str, ...], role: str
) -> None:
    client = composed_app(build_directory, issuer).client()
    sign_in(client, issuer, "anna-subject", member_claims(groups=groups, username="anna"))

    response = client.get("/api/account")

    assert (response.status_code, response.json()) == (200, {"username": "anna", "role": role})


def test_a_person_outside_the_login_group_lands_on_no_access_and_holds_no_session(
    build_directory: Path, issuer: FakeIssuer
) -> None:
    client = composed_app(build_directory, issuer).client()
    authorization_url = client.get("/auth/start").headers["location"]
    callback_query = issuer.authorize(authorization_url, subject="bruno-subject", claims=member_claims(groups=()))

    callback = client.get(f"/auth/callback?{callback_query}")

    assert (callback.status_code, callback.headers["location"]) == (303, "/no-access")
    assert dict(client.cookies) == {}
    assert client.get("/api/account").status_code == 401
