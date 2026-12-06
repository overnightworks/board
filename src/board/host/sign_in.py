"""Board's sign-in, composed once at start: the realm's discovery, the two secrets, the session gate and webauth's
routes. Everything that decides who gets in is webauth's; this module hands it Board's settings, pages and stores."""

from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from agents.mcp_wire import MCP_ENDPOINT_PATH
from agents.turn import MAX_EVENT_BYTES
from webauth import WebAuthError
from webauth.admission import AdmissionConfig
from webauth.config import SessionLifetime, WebAuthConfig, WebAuthSettingError
from webauth.middleware import SessionGate
from webauth.oidc import discover_oidc_client_config
from webauth.policies import (
    BodySizePolicy,
    BodySizeRule,
    CacheControlRule,
    CspDirective,
    CsrfPolicy,
    PathRules,
    PublicRule,
    RateLimitPolicy,
    SecurityHeadersPolicy,
    default_content_security_policy,
)
from webauth.rate_limit import SingleProcessRateLimitBackend
from webauth.sign_in_routes import LogoutPageText, SignInPaths
from webauth.web_auth import IssuerCalls, OidcSignIn, SignInPages, WebAuth, WebAuthSettings

from board.config.secret_files import StartRefusedError, read_secret_file
from board.config.settings import (
    ADMIN_GROUP_SETTING,
    CLIENT_ID_SETTING,
    LOGIN_GROUP_SETTING,
    MCP_CLIENT_ID_SETTING,
    MCP_SCOPE_SETTING,
    OIDC_CLIENT_SECRET_FILE_SETTING,
    OIDC_ISSUER_SETTING,
    PUBLIC_ORIGIN_SETTING,
    SESSION_SECRET_FILE_SETTING,
)
from board.web.api import API_PREFIX
from board.web.health import HEALTH_PATHS
from board.web.languages import APP_LANGUAGES, request_language
from board.web.pages import SIGN_IN_ADDRESSES
from board.web.words import text

if TYPE_CHECKING:
    from fastapi import Request
    from pydantic import SecretStr
    from webauth.oidc import OidcClientConfig, ProviderMetadataFetch
    from webauth.web_auth import WebAuthStores

    from board.config.settings import RealmSettings, SignInSettings
    from board.web.pages import Pages

SIGN_IN_PATHS = SignInPaths()
OIDC_SCOPES = ("openid", "profile", "groups")
OIDC_LEEWAY_SECONDS = 30
SESSION_LIFETIME_SECONDS = 12 * 60 * 60
# The Board setting each field or peer of a `WebAuthSettingError` that Board's calls can raise is blamed on.
SETTING_OF_REFUSED_FIELD = {
    "issuer": OIDC_ISSUER_SETTING,
    "client_id": CLIENT_ID_SETTING,
    "client_secret": OIDC_CLIENT_SECRET_FILE_SETTING,
    "redirect_uri": PUBLIC_ORIGIN_SETTING,
    "post_logout_redirect_uri": PUBLIC_ORIGIN_SETTING,
    "allowed_hosts_exact": PUBLIC_ORIGIN_SETTING,
    "session_secret": SESSION_SECRET_FILE_SETTING,
    "admin_group": ADMIN_GROUP_SETTING,
    "login_group": LOGIN_GROUP_SETTING,
    # What `install` refuses for the people routes: the app's name is the login group's.
    "oidc.groups.login_group": LOGIN_GROUP_SETTING,
    # What `ProtectedResource` refuses: the endpoint URL is the public origin's, the party is the MCP client's.
    "url": PUBLIC_ORIGIN_SETTING,
    "scope": MCP_SCOPE_SETTING,
    "client_ids": MCP_CLIENT_ID_SETTING,
}
PROBE_METHODS = frozenset({"GET", "HEAD"})
HEALTH_PATH_RULES = PathRules(exact=HEALTH_PATHS)
# What the API answers is about the signed-in person and changes under them, so no cache keeps it.
API_NOT_STORED = CacheControlRule(PathRules(prefixes=(API_PREFIX,)), "no-store")
# The front reads a body up to `MAX_EVENT_BYTES` and refuses more itself; webauth's smaller default would answer first.
MCP_BODY_SIZE = BodySizePolicy(
    rules=(BodySizeRule(PathRules(exact=frozenset({MCP_ENDPOINT_PATH})), MAX_EVENT_BYTES, methods=frozenset({"POST"})),)
)


@dataclass(frozen=True)
class SignInConfiguration:
    """What Board signs in with that is not its own page or store: its settings and the two calls to the issuer, which
    a test replaces."""

    settings: SignInSettings
    realm: RealmSettings
    issuer_calls: IssuerCalls
    fetch_provider_metadata: ProviderMetadataFetch


def refused_setting(refusal: WebAuthSettingError) -> StartRefusedError:
    """The start's refusal naming the setting behind `refusal`, and the setting of its peer when the rule relates two;
    a field the map lacks is Board's own defect."""
    if refusal.field not in SETTING_OF_REFUSED_FIELD or refusal.peer not in {None, *SETTING_OF_REFUSED_FIELD}:
        raise refusal
    relation = refusal.rule if refusal.peer is None else f"{refusal.rule} {SETTING_OF_REFUSED_FIELD[refusal.peer]}"
    return StartRefusedError(f"{SETTING_OF_REFUSED_FIELD[refusal.field]} is refused: {relation}")


def _discovered_client(
    settings: SignInSettings,
    realm: RealmSettings,
    client_secret: SecretStr,
    fetch_provider_metadata: ProviderMetadataFetch,
) -> OidcClientConfig:
    """The client the issuer's discovery document describes; no refusal repeats a value."""
    try:
        return discover_oidc_client_config(
            settings.oidc_issuer,
            fetch_provider_metadata=fetch_provider_metadata,
            client_id=realm.client_id,
            client_secret=client_secret,
            redirect_uri=settings.public_origin + SIGN_IN_PATHS.callback,
            post_logout_redirect_uri=settings.public_origin + SIGN_IN_ADDRESSES.signed_out,
            scopes=OIDC_SCOPES,
            leeway_seconds=OIDC_LEEWAY_SECONDS,
        )
    except WebAuthSettingError as refusal:
        raise refused_setting(refusal) from None
    except WebAuthError as failure:
        raise StartRefusedError(f"{OIDC_ISSUER_SETTING} names an issuer whose discovery failed: {failure}") from None


def _web_auth_config(settings: SignInSettings, session_secret: SecretStr) -> WebAuthConfig:
    try:
        return WebAuthConfig(
            session_secret=session_secret,
            # One budget per process; with more than one replica a client's budget multiplies by their number.
            rate_limits=SingleProcessRateLimitBackend(),
            allowed_hosts_exact=frozenset({urlsplit(settings.public_origin).netloc.lower()}),
            session_lifetime=SessionLifetime(
                idle_seconds=SESSION_LIFETIME_SECONDS, absolute_max_age_seconds=SESSION_LIFETIME_SECONDS
            ),
            cookie_samesite="lax",
            cookie_secure=True,
        )
    except WebAuthSettingError as refusal:
        raise refused_setting(refusal) from None


def _admission(realm: RealmSettings, client: OidcClientConfig) -> AdmissionConfig:
    try:
        return AdmissionConfig(bound_issuer=client.issuer, login_group=realm.login_group, admin_group=realm.admin_group)
    except WebAuthSettingError as refusal:
        raise refused_setting(refusal) from None


def _logout_page_text(request: Request) -> LogoutPageText:
    language = request_language(request)
    return LogoutPageText(language=language, button_label=text(language, "logout.button"))


def build_sign_in(sign_in: SignInConfiguration, *, pages: Pages, stores: WebAuthStores) -> WebAuth:
    """Board's auth, built before its routes: webauth serves the sign-in routes and the gate once `install` puts them
    on the app. Raises `StartRefusedError` for a secret file that cannot be read, a setting webauth refuses and a
    discovery that fails. The issuer's `ui_locales` and the log-out page follow the request's language."""
    settings, realm = sign_in.settings, sign_in.realm
    client_secret = read_secret_file(settings.oidc_client_secret_file, OIDC_CLIENT_SECRET_FILE_SETTING)
    session_secret = read_secret_file(settings.session_secret_file, SESSION_SECRET_FILE_SETTING)
    client = _discovered_client(settings, realm, client_secret, sign_in.fetch_provider_metadata)
    return WebAuth.build(
        WebAuthSettings(
            config=_web_auth_config(settings, session_secret),
            max_sessions=None,
            security_headers=SecurityHeadersPolicy(
                content_security_policy=default_content_security_policy(
                    pages.shell.script_hashes, added_sources={CspDirective.STYLE_SRC: pages.shell.style_sources}
                ),
                cache_control_rules=(API_NOT_STORED,),
            ),
            csrf_origin=CsrfPolicy(),
            body_size=MCP_BODY_SIZE,
            rate_limit=RateLimitPolicy(exempt=HEALTH_PATH_RULES),
            languages=APP_LANGUAGES,
        ),
        oidc=OidcSignIn(
            client=client,
            sign_in_paths=SIGN_IN_PATHS,
            keeps_id_token=True,
            groups=_admission(realm, client),
            pages=SignInPages(
                refused=pages.sign_in_pages.refused,
                logout_page_text=_logout_page_text,
                ui_language=request_language,
            ),
            issuer_calls=sign_in.issuer_calls,
        ),
        stores=stores,
        front=settings.trusted_proxies,
        gate=SessionGate(
            login_redirect=SIGN_IN_PATHS.login_redirect,
            public=(pages.sign_in_pages.public_rule, PublicRule(HEALTH_PATH_RULES, methods=PROBE_METHODS)),
        ),
    )
