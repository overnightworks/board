"""Board's sign-in, composed once at start: the realm's discovery, the two secrets, the session gate and webauth's
routes. Everything that decides who gets in is webauth's; this module hands it Board's settings, pages and stores."""

from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from webauth import WebAuthError
from webauth.admission import AdmissionConfig
from webauth.config import SessionLifetime, WebAuthConfig
from webauth.middleware import SessionGate
from webauth.oidc import discover_oidc_client_config
from webauth.policies import (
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
    LOGIN_GROUP_SETTING,
    OIDC_CLIENT_SECRET_FILE_SETTING,
    OIDC_ISSUER_SETTING,
    PUBLIC_ORIGIN_SETTING,
    SESSION_SECRET_FILE_SETTING,
)
from board.web.health import HEALTH_PATHS
from board.web.languages import language_of_request
from board.web.pages import SIGN_IN_ADDRESSES
from board.web.words import text

if TYPE_CHECKING:
    from fastapi import Request
    from pydantic import SecretStr
    from webauth.oidc import OidcClientConfig, ProviderMetadataFetch
    from webauth.web_auth import WebAuthStores

    from board.config.settings import RealmSettings, SignInSettings
    from board.web.pages import Pages

SIGN_IN_PATHS = SignInPaths(
    start="/auth/start", callback="/auth/callback", logout="/logout", backchannel_logout="/auth/backchannel-logout"
)
OIDC_SCOPES = ("openid", "profile", "groups")
OIDC_LEEWAY_SECONDS = 30
SESSION_LIFETIME_SECONDS = 12 * 60 * 60
# The fields of webauth's refusal that Board derives from the public origin; every other field comes from the issuer.
_ORIGIN_DERIVED_FIELDS = ("redirect_uri", "post_logout_redirect_uri")
PROBE_METHODS = frozenset({"GET", "HEAD"})
HEALTH_PATH_RULES = PathRules(exact=HEALTH_PATHS)


@dataclass(frozen=True)
class SignInConfiguration:
    """What Board signs in with that is not its own page or store: its settings and the two calls to the issuer, which
    a test replaces."""

    settings: SignInSettings
    realm: RealmSettings
    issuer_calls: IssuerCalls
    fetch_provider_metadata: ProviderMetadataFetch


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
    except ValueError as refusal:
        setting = PUBLIC_ORIGIN_SETTING if str(refusal).startswith(_ORIGIN_DERIVED_FIELDS) else OIDC_ISSUER_SETTING
        raise StartRefusedError(f"{setting} is refused: {refusal}") from None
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
    except ValueError as refusal:
        raise StartRefusedError(f"{SESSION_SECRET_FILE_SETTING} is refused: {refusal}") from None


def _admission(realm: RealmSettings, client: OidcClientConfig) -> AdmissionConfig:
    try:
        return AdmissionConfig(bound_issuer=client.issuer, login_group=realm.login_group, admin_group=realm.admin_group)
    except ValueError:
        raise StartRefusedError(f"{ADMIN_GROUP_SETTING} must lie below {LOGIN_GROUP_SETTING}") from None


def _logout_page_text(request: Request) -> LogoutPageText:
    language = language_of_request(request)
    return LogoutPageText(language=language, button_label=text(language, "logout.button"))


def build_sign_in(sign_in: SignInConfiguration, *, pages: Pages, stores: WebAuthStores) -> WebAuth:
    """Board's auth, built before its routes: webauth serves the sign-in routes and the gate once `install` puts them
    on the app. Raises `StartRefusedError` for a secret file that cannot be read, a setting webauth refuses and a
    discovery that fails."""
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
                )
            ),
            csrf_origin=CsrfPolicy(),
            rate_limit=RateLimitPolicy(exempt=HEALTH_PATH_RULES),
        ),
        oidc=OidcSignIn(
            client=client,
            sign_in_paths=SIGN_IN_PATHS,
            keeps_id_token=True,
            groups=_admission(realm, client),
            pages=SignInPages(
                refused=pages.sign_in_pages.refused,
                logout_page_text=_logout_page_text,
                ui_language=language_of_request,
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
