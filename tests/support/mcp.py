"""The tokens a client brings to Board's MCP endpoint, signed by the issuer that runs in the test."""

import asyncio
import json
from contextlib import contextmanager
from dataclasses import dataclass
from http import HTTPStatus
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

import httpx2
from agents.mcp_client import open_member_session
from agents.mcp_client.results import Relayed
from agents.mcp_wire import MCP_ENDPOINT_PATH, PROTOCOL_VERSION, PROTOCOL_VERSION_HEADER
from agents.member import CallMeta
from agents.turn import Principal
from mcp.shared.inbound import MCP_METHOD_HEADER
from mcp_types import CLIENT_CAPABILITIES_META_KEY, PROTOCOL_VERSION_META_KEY
from pydantic import SecretStr
from webauth.ports import AccountKind

from board.web.centre import CENTRE
from tests.support.access_token import access_token
from tests.support.card import ask_arguments
from tests.support.loopback import LOOPBACK_HOST, ToLoopback
from tests.support.people import seat_account, seed_account
from tests.support.sign_in import AGENT_GROUP, ISSUER_URL, MCP_GROUP, MCP_SCOPE, PUBLIC_ORIGIN

if TYPE_CHECKING:
    from collections.abc import Collection, Generator, Iterator, Mapping
    from contextlib import AbstractAsyncContextManager, AbstractContextManager

    from agents.mcp_client import MemberSession
    from agents.mcp_server import AgentPlaceStore
    from agents.member import MemberFacts, MemberStanding, Party, PlaceRef, PlaceWindow, RelayedCallRefusal
    from agents.tools import ToolDeclaration, ToolOutcome
    from agents.turn import JsonObject
    from webauth.testing import FakeIssuer

    from tests.support.scratch_database import ScratchDatabase

DISCOVER = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "server/discover", "params": {}})
AGENT_CLIENT_ID = "agent-mozart"
AGENT_SUBJECT = "agent-subject"
AGENT_OWNER = "owner-account"
LISTENER = "listener-anna"
CONCERNED = "concerned-berta"
METADATA_PATH = "/.well-known/oauth-protected-resource/mcp"


def resource_token(issuer: FakeIssuer, url: str, subject: str, claims: Mapping[str, object] | None = None) -> str:
    """The access token of an agent's own client for the resource at `url`, as the realm signs it; `claims` replace its
    members."""
    return access_token(
        issuer,
        {
            "aud": url,
            "sub": subject,
            "azp": AGENT_CLIENT_ID,
            "scope": MCP_SCOPE,
            "groups": [AGENT_GROUP, MCP_GROUP],
            "agent_owner": AGENT_OWNER,
            "agent_name": "Mozart",
            **(claims or {}),
        },
    )


def request_to_loopback(
    method: str, port: int, path: str, token: str | None = None, *, content: str | bytes | None = None, **headers: str
) -> httpx2.Response:
    """A request to Board, which listens on loopback `port` and answers to its public origin's host."""
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.request(
        method,
        f"http://{LOOPBACK_HOST}:{port}{path}",
        content=content,
        headers={"Host": urlsplit(PUBLIC_ORIGIN).netloc, **headers},
    )


def post_to_loopback(
    port: int, token: str | None = None, *, body: str | bytes = DISCOVER, **headers: str
) -> httpx2.Response:
    """A POST of `body` to Board's MCP endpoint."""
    return request_to_loopback(
        "POST", port, MCP_ENDPOINT_PATH, token, content=body, **{"Content-Type": "application/json", **headers}
    )


def member_session_on_loopback(port: int, url: str, token: str) -> AbstractAsyncContextManager[MemberSession]:
    """A member session that discovers the endpoint at `url` with `token`, over Board's loopback `port`."""
    return open_member_session(url, lambda: SecretStr(token), transport=ToLoopback(port))


def tools_declared_to(port: int, url: str, token: str) -> tuple[ToolDeclaration, ...]:
    """The tools the endpoint declares to a member session that discovered it with `token`."""

    async def declared() -> tuple[ToolDeclaration, ...]:
        async with member_session_on_loopback(port, url, token) as session:
            return await session.declared_tools()

    return asyncio.run(declared())


def tool_called_by(
    port: int, url: str, token: str, name: str, arguments: JsonObject, meta: CallMeta | None
) -> ToolOutcome | Relayed[ToolOutcome] | RelayedCallRefusal:
    """The answer to the call of tool `name` from a member session that discovered the endpoint with `token`: the
    tool's outcome for a call without a meta, else what the front relayed or refused."""

    async def call() -> ToolOutcome | Relayed[ToolOutcome] | RelayedCallRefusal:
        async with member_session_on_loopback(port, url, token) as session:
            if meta is None:
                return await session.invoke(name, arguments)
            return await session.invoke(name, arguments, meta=meta)

    return asyncio.run(call())


def window_read_by(port: int, url: str, token: str, place: PlaceRef) -> PlaceWindow | None:
    """The window of `place` as a member session that discovered the endpoint with `token` reads it, or none when the
    app shows it to that member no more."""

    async def read() -> PlaceWindow | None:
        async with member_session_on_loopback(port, url, token) as session:
            return await session.read_place(place)

    return asyncio.run(read())


def meta_of_the_present(port: int, url: str, token: str, listeners: tuple[str, ...] = (LISTENER,)) -> CallMeta:
    """The meta of a call whose turn reached `listeners`, told the present the member of `token` reads in its window."""
    window = window_read_by(port, url, token, CENTRE)
    assert window is not None
    return people_meta(told_present=window.present or (), listeners=listeners)


def tool_relayed(
    issuer: FakeIssuer,
    mcp_url: str,
    port: int,
    name: str,
    arguments: JsonObject,
    meta: CallMeta | None = None,
) -> Relayed[ToolOutcome]:
    """The answer to the agent's call of tool `name` with the people of `meta`, told the present its window reads, which
    the front relayed."""
    token = resource_token(issuer, mcp_url, AGENT_SUBJECT)
    told = meta or meta_of_the_present(port, mcp_url, token)
    answer = tool_called_by(port, mcp_url, token, name, arguments, told)
    assert isinstance(answer, Relayed)
    return answer


def card_asked(
    issuer: FakeIssuer, mcp_url: str, port: int, arguments: JsonObject | None = None, meta: CallMeta | None = None
) -> Relayed[ToolOutcome]:
    """The answer to the agent's ask of `arguments`, relayed as `tool_relayed` relays it."""
    return tool_relayed(issuer, mcp_url, port, "ask", arguments or ask_arguments(), meta)


def written_of(answer: Relayed[ToolOutcome]) -> bool:
    assert not answer.answer.is_error
    return json.loads(answer.answer.content)["written"]


def _request_of_method(method: str, params: Mapping[str, object] | None = None) -> tuple[str, dict[str, str]]:
    """The body and the protocol headers of a request of `method` on the revision the front speaks."""
    meta: dict[str, object] = {PROTOCOL_VERSION_META_KEY: PROTOCOL_VERSION, CLIENT_CAPABILITIES_META_KEY: {}}
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**(params or {}), "_meta": meta}}
    return json.dumps(body), {PROTOCOL_VERSION_HEADER: PROTOCOL_VERSION, MCP_METHOD_HEADER: method}


@dataclass(frozen=True)
class Listen:
    """An open listen: the addresses its acknowledgement honors, and the stream the changes arrive on."""

    honored: list[str]
    lines: Iterator[str]

    def next_pulse(self) -> str:
        """The address of the next change the stream tells, once it arrives."""
        for line in self.lines:
            if line.startswith("data:"):
                return json.loads(line.removeprefix("data:"))["params"]["uri"]
        raise AssertionError("the stream ended without a pulse")

    def completion(self) -> dict[str, Any]:
        """The last message of the stream, read until the server completes it."""
        *_, last = (line for line in self.lines if line.startswith("data:"))
        return json.loads(last.removeprefix("data:"))


def _listen_request(port: int, token: str, uri: str, origin: str) -> AbstractContextManager[httpx2.Response]:
    """The answer to the request that opens a listen of `token`'s bearer on `uri`, streamed while the block runs."""
    body, headers = _request_of_method("subscriptions/listen", {"notifications": {"resourceSubscriptions": [uri]}})
    return httpx2.stream(
        "POST",
        f"http://{LOOPBACK_HOST}:{port}{MCP_ENDPOINT_PATH}",
        content=body,
        headers={
            "Host": urlsplit(origin).netloc,
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            **headers,
        },
    )


def discover_status(port: int, token: str) -> int:
    """The status of the discovery of `token`'s bearer on the revision the front speaks."""
    body, headers = _request_of_method("server/discover")
    return post_to_loopback(port, token, body=body, **headers).status_code


def listen_status(port: int, token: str, uri: str) -> int:
    """The status of the request that opens a listen of `token`'s bearer on `uri`."""
    with _listen_request(port, token, uri, PUBLIC_ORIGIN) as response:
        return response.status_code


@contextmanager
def listening_on(port: int, token: str, uri: str, origin: str = PUBLIC_ORIGIN) -> Generator[Listen]:
    """The listen of `token`'s bearer on `uri`, open while the block runs; it yields the acknowledgement's honored
    addresses and the pulses that follow. `origin` is the public origin the app answers to."""
    with _listen_request(port, token, uri, origin) as response:
        assert response.status_code == HTTPStatus.OK, response.read()
        lines = response.iter_lines()
        yield Listen(_honored_by(lines), lines)


def _honored_by(lines: Iterator[str]) -> list[str]:
    for line in lines:
        if line.startswith("data:"):
            return json.loads(line.removeprefix("data:"))["params"]["notifications"]["resourceSubscriptions"]
    raise AssertionError("the stream ended without an acknowledgement")


def resources_honored_to_a_listen(port: int, token: str, uri: str) -> list[str]:
    """The addresses the acknowledgement of a listen on `uri` honors, the listen of `token`'s bearer."""
    with listening_on(port, token, uri) as listen:
        return listen.honored


def resource_list_answer(port: int, token: str) -> dict[str, Any]:
    """The JSON-RPC answer of `resources/list` to `token`'s bearer: its result, or its error."""
    body, headers = _request_of_method("resources/list")
    answer = post_to_loopback(port, token, body=body, **headers)
    assert answer.status_code == HTTPStatus.OK, answer.text
    return answer.json()


def resources_listed_to(port: int, token: str) -> list[str]:
    """The addresses `resources/list` answers `token`'s bearer with."""
    return [resource["uri"] for resource in resource_list_answer(port, token)["result"]["resources"]]


def standing_read_by(port: int, url: str, token: str) -> MemberStanding:
    """The standing a member session that discovered the endpoint with `token` reads."""

    async def read() -> MemberStanding:
        async with member_session_on_loopback(port, url, token) as session:
            return await session.read_standing()

    return asyncio.run(read())


def people_meta(
    *,
    told_present: tuple[Party, ...] = (),
    listeners: tuple[str, ...] | None = (LISTENER,),
    concerned: tuple[str, ...] | None = (CONCERNED,),
    issuer: str = ISSUER_URL,
) -> CallMeta:
    """The meta of a call told `told_present`, whose turn reached `listeners` and drew on `concerned`, named under
    `issuer`."""

    def principals(subjects: tuple[str, ...] | None) -> tuple[Principal, ...] | None:
        return None if subjects is None else tuple(Principal(iss=issuer, sub=subject) for subject in subjects)

    return CallMeta(told_present=told_present, listeners=principals(listeners), concerned=principals(concerned))


def lease_of(store: AgentPlaceStore, subject: str) -> MemberFacts | None:
    """The owner and the name the lease of the agent account `subject` keeps in `store`, or none while it holds none."""
    principal = Principal(iss=ISSUER_URL, sub=subject)
    return asyncio.run(store.facts([principal])).get(principal)


def seat_the_agent(database: ScratchDatabase, generation: str = "stay-1", admitted: Collection[str] = ()) -> None:
    """The agent's account and its owner's, and the agent's seat at the centre for the stay of `generation`, to which
    the `admitted` people, whose accounts exist, are admitted."""
    seed_account(database, AGENT_OWNER)
    seed_account(database, AGENT_SUBJECT, kind=AccountKind.AGENT)
    seat_account(AGENT_SUBJECT, owner=AGENT_OWNER, generation=generation, admitted=admitted)
