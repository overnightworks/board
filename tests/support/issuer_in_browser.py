"""The realm's pages, served to a browser: the fake issuer serves no socket, and Playwright does not route the hops of
a server's redirect chain, so the two endpoints a browser visits (authorization and end-session) run as an https
server on loopback that answers the redirects the real issuer would send."""

import datetime
import json
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from starlette.applications import Starlette
from starlette.responses import RedirectResponse
from starlette.routing import Route

from board.host.sign_in import SIGN_IN_PATHS
from tests.support.loopback import SignalingServer
from tests.support.sign_in import LOGIN_GROUP, member_claims

if TYPE_CHECKING:
    import socket
    from collections.abc import Generator, Mapping
    from pathlib import Path

    from starlette.requests import Request
    from starlette.responses import Response
    from webauth_testing import FakeIssuer

SERVER_START_DEADLINE_SECONDS = 20
SERVER_STOP_TIMEOUT_SECONDS = 10


@dataclass
class PersonAtTheIssuer:
    """The person who signs in at the issuer in one test: a member of the login group unless the test changes
    `claims`, or a person who turns the sign-in down."""

    subject: str
    claims: Mapping[str, object] = field(default_factory=lambda: member_claims(groups=(LOGIN_GROUP,)))
    refuses: bool = False
    authorization_urls: list[str] = field(default_factory=lambda: list[str]())
    callback_queries: list[str] = field(default_factory=lambda: list[str]())
    end_session_forms: list[dict[str, str]] = field(default_factory=lambda: list[dict[str, str]]())

    def start_over(self, subject: str) -> None:
        """A new person for the next test, on the pages the server already runs."""
        self.subject = subject
        self.claims = member_claims(groups=(LOGIN_GROUP,))
        self.refuses = False
        self.authorization_urls.clear()
        self.callback_queries.clear()
        self.end_session_forms.clear()


@dataclass(frozen=True)
class RunningBoard:
    """A Board that `board serve` composed over a migrated database, reached at `origin`."""

    origin: str
    issuer: FakeIssuer
    person: PersonAtTheIssuer
    session_cookie_name: str


def issuer_pages(issuer: FakeIssuer, issuer_url: str, board_origin: str, person: PersonAtTheIssuer) -> Starlette:
    """The issuer's authorization and end-session endpoints as its metadata names them, answering for `person`;
    `board_origin` is where the callback and the post-logout page live."""
    metadata: dict[str, str] = json.loads(issuer.fetch_provider_metadata(issuer_url))

    def authorization(request: Request) -> Response:
        url = str(request.url)
        person.authorization_urls.append(url)
        callback_query = (
            issuer.refuse_authorization(url)
            if person.refuses
            else issuer.authorize(url, subject=person.subject, claims=person.claims)
        )
        person.callback_queries.append(callback_query)
        return RedirectResponse(f"{board_origin}{SIGN_IN_PATHS.callback}?{callback_query}", status_code=302)

    async def end_session(request: Request) -> Response:
        body = parse_qs((await request.body()).decode())
        form = {name: values[0] for name, values in body.items()}
        person.end_session_forms.append(form)
        return RedirectResponse(issuer.end_session(form), status_code=303)

    return Starlette(
        routes=[
            Route(urlsplit(metadata["authorization_endpoint"]).path, authorization),
            Route(urlsplit(metadata["end_session_endpoint"]).path, end_session, methods=["POST"]),
        ]
    )


def write_self_signed_certificate(directory: Path) -> tuple[Path, Path]:
    """A certificate for `localhost`, which the browser of a test accepts by `ignore_https_errors`."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    key_file, certificate_file = directory / "issuer-key.pem", directory / "issuer-certificate.pem"
    key_file.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    certificate_file.write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    return key_file, certificate_file


@contextmanager
def serving_over_https(app: Starlette, listener: socket.socket, directory: Path) -> Generator[None]:
    """Serves `app` on `listener` over https until the block ends."""
    key_file, certificate_file = write_self_signed_certificate(directory)
    settled = threading.Event()
    server = SignalingServer(
        uvicorn.Config(app, log_config=None, ssl_keyfile=str(key_file), ssl_certfile=str(certificate_file)), settled
    )

    def run_server() -> None:
        try:
            server.run(sockets=[listener])
        finally:
            settled.set()

    thread = threading.Thread(target=run_server, daemon=True)
    thread.start()
    settled.wait(SERVER_START_DEADLINE_SECONDS)
    if not server.started:
        raise RuntimeError("the issuer's pages did not start")
    try:
        yield
    finally:
        server.should_exit = True
        thread.join(timeout=SERVER_STOP_TIMEOUT_SECONDS)
