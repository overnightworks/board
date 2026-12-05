"""Access tokens as the realm signs them, for the bearer paths of Board."""

import time
from typing import TYPE_CHECKING

from tests.support.sign_in import ISSUER_URL

if TYPE_CHECKING:
    from collections.abc import Mapping

    from webauth_testing import FakeIssuer

TOKEN_LIFETIME_SECONDS = 300
ACCESS_TOKEN_TYPE = "at+jwt"  # noqa: S105 - the JWT header's type word and no credential


def access_token(issuer: FakeIssuer, claims: Mapping[str, object], *, header: Mapping[str, str] | None = None) -> str:
    """The token `issuer` signs for `claims`, which name at least the `sub`; the issuer, the times and the token id are
    the realm's unless `claims` replace them, and `header` replaces the members of the JWT header."""
    now = int(time.time())
    return issuer.sign(
        {
            "iss": ISSUER_URL,
            "iat": now,
            "exp": now + TOKEN_LIFETIME_SECONDS,
            "jti": f"token-of-{claims['sub']}",
            **claims,
        },
        header={"typ": ACCESS_TOKEN_TYPE, **(header or {})},
    )
