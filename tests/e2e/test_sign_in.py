"""Board's sign-in in Chromium, in each language its catalogs hold: a member signs in and sees the language the account
names, everyone else is stopped, and the log-out of the account menu and of the no-access page ends at the issuer."""

import logging
from typing import TYPE_CHECKING
from urllib.parse import parse_qs, urlsplit

import pytest
from design.words import text as kit_text
from playwright.sync_api import expect

from board.host.sign_in import SIGN_IN_PATHS
from board.web.account import ACCOUNT_PATH
from board.web.words import LANGUAGES, text
from tests.support.sign_in import ADMIN_GROUP, LOGIN_GROUP, member_claims

if TYPE_CHECKING:
    from playwright.sync_api import APIRequestContext, BrowserContext, Page

    from board.web.words import Language
    from tests.support.issuer_in_browser import PersonAtTheIssuer, RunningBoard

pytestmark = pytest.mark.e2e

in_each_language = pytest.mark.parametrize("browser_language", LANGUAGES)


def session_cookie_names(context: BrowserContext) -> set[str]:
    return {cookie.get("name", "") for cookie in context.cookies()}


def account_status(context: BrowserContext, board: RunningBoard) -> int:
    return context.request.get(f"{board.origin}{ACCOUNT_PATH}").status


def sign_in_as_a_member(context: BrowserContext, board: RunningBoard) -> Page:
    page = context.new_page()
    page.goto(board.origin)
    expect(page).to_have_url(f"{board.origin}/")
    return page


@in_each_language
def test_a_navigation_without_a_session_goes_to_the_start_route_and_on_to_the_issuer(
    context: BrowserContext, board: RunningBoard, person: PersonAtTheIssuer, browser_language: Language
) -> None:
    page = context.new_page()
    requests: list[str] = []
    page.on("request", lambda request: requests.append(request.url))

    page.goto(board.origin)

    expect(page).to_have_url(f"{board.origin}/")
    [start] = [url for url in requests if urlsplit(url).path == SIGN_IN_PATHS.start]
    [authorization_url] = person.authorization_urls
    assert parse_qs(urlsplit(start).query) == {"next": ["/"]}
    assert parse_qs(urlsplit(authorization_url).query)["ui_locales"] == [browser_language]
    assert requests.index(start) < requests.index(authorization_url)


@in_each_language
def test_without_a_session_the_sign_in_page_answers_and_the_account_and_the_probes_do_not_need_one(
    context: BrowserContext, board: RunningBoard, browser_language: Language
) -> None:
    page = context.new_page()

    page.goto(f"{board.origin}/login")

    expect(page.get_by_role("heading", level=1)).to_contain_text(kit_text(browser_language, "signIn.loggedOut"))
    assert account_status(context, board) == 401
    assert [context.request.get(f"{board.origin}{path}").status for path in ("/health", "/health/live")] == [200, 200]


@in_each_language
def test_a_member_signs_in_lands_on_the_home_page_and_holds_a_session(
    context: BrowserContext, board: RunningBoard, browser_language: Language
) -> None:
    page = sign_in_as_a_member(context, board)

    expect(page.get_by_role("heading", level=1)).to_have_text(text(browser_language, "home.title"))
    assert board.session_cookie_name in session_cookie_names(context)
    account = context.request.get(f"{board.origin}{ACCOUNT_PATH}")
    assert (account.status, account.json()) == (200, {"username": "anna", "role": "user"})


@pytest.mark.parametrize(
    ("browser_language", "account_language"),
    [pytest.param("de", "en", id="an-english-account-in-a-german-browser"), pytest.param("en", "de", id="the-reverse")],
)
def test_the_page_follows_the_language_the_account_names_before_the_browsers(
    context: BrowserContext, board: RunningBoard, person: PersonAtTheIssuer, account_language: Language
) -> None:
    person.claims = {**member_claims(), "locale": account_language}

    page = sign_in_as_a_member(context, board)

    expect(page.locator("html")).to_have_attribute("lang", account_language)
    expect(page.get_by_role("heading", level=1)).to_have_text(text(account_language, "home.title"))


@in_each_language
def test_the_account_menus_log_out_ends_the_session_and_lands_on_login(
    context: BrowserContext, board: RunningBoard, person: PersonAtTheIssuer, browser_language: Language
) -> None:
    page = sign_in_as_a_member(context, board)
    assert account_status(context, board) == 200

    page.get_by_role("button", name="anna").click()
    page.get_by_role("button", name=kit_text(browser_language, "account.logOut")).click()

    expect(page).to_have_url(f"{board.origin}/login")
    expect(page.get_by_role("heading", level=1)).to_contain_text(kit_text(browser_language, "signIn.loggedOut"))
    assert len(person.end_session_forms) == 1
    assert account_status(context, board) == 401


def test_a_member_of_the_admin_group_is_an_admin(
    context: BrowserContext, board: RunningBoard, person: PersonAtTheIssuer
) -> None:
    person.claims = member_claims(groups=(LOGIN_GROUP, ADMIN_GROUP))
    sign_in_as_a_member(context, board)

    assert context.request.get(f"{board.origin}{ACCOUNT_PATH}").json() == {"username": "anna", "role": "admin"}


@in_each_language
def test_a_person_outside_the_login_group_lands_on_no_access_and_holds_no_session(
    context: BrowserContext, board: RunningBoard, person: PersonAtTheIssuer, browser_language: Language
) -> None:
    person.claims = member_claims(groups=())
    page = context.new_page()

    page.goto(board.origin)

    expect(page).to_have_url(f"{board.origin}/no-access")
    expect(page.locator("html")).to_have_attribute("lang", browser_language)
    expect(page.get_by_role("heading", level=1)).to_contain_text(kit_text(browser_language, "signIn.noAccess"))
    assert board.session_cookie_name not in session_cookie_names(context)
    assert account_status(context, board) == 401


@in_each_language
def test_a_sign_in_the_issuer_turns_down_shows_the_login_failed_page_with_403(
    context: BrowserContext, board: RunningBoard, person: PersonAtTheIssuer, browser_language: Language
) -> None:
    person.refuses = True
    page = context.new_page()

    with page.expect_response(lambda response: urlsplit(response.url).path == SIGN_IN_PATHS.callback) as callback:
        page.goto(board.origin)

    assert callback.value.status == 403
    expect(page.get_by_role("heading", level=1)).to_contain_text(kit_text(browser_language, "signIn.loginFailed"))
    assert board.session_cookie_name not in session_cookie_names(context)


def test_a_back_channel_logout_token_ends_the_session(
    context: BrowserContext, board: RunningBoard, person: PersonAtTheIssuer, issuer_call: APIRequestContext
) -> None:
    sign_in_as_a_member(context, board)
    assert account_status(context, board) == 200

    ended = issuer_call.post(
        f"{board.origin}{SIGN_IN_PATHS.backchannel_logout}",
        form={"logout_token": board.issuer.logout_token(person.subject)},
    )

    assert ended.status == 200
    assert account_status(context, board) == 401


def test_a_malformed_back_channel_logout_token_is_answered_400(
    board: RunningBoard, issuer_call: APIRequestContext
) -> None:
    refused = issuer_call.post(
        f"{board.origin}{SIGN_IN_PATHS.backchannel_logout}", form={"logout_token": "not-a-token"}
    )

    assert refused.status == 400


@in_each_language
def test_the_log_out_button_of_the_no_access_page_ends_the_session_at_the_issuer_and_lands_on_login(
    context: BrowserContext, board: RunningBoard, person: PersonAtTheIssuer, browser_language: Language
) -> None:
    person.claims = member_claims(groups=())
    page = context.new_page()
    page.goto(board.origin)
    expect(page).to_have_url(f"{board.origin}/no-access")

    page.get_by_role("button", name=kit_text(browser_language, "signIn.logOut")).click()

    expect(page).to_have_url(f"{board.origin}/login")
    expect(page.get_by_role("heading", level=1)).to_contain_text(kit_text(browser_language, "signIn.loggedOut"))
    assert len(person.end_session_forms) == 1


def test_no_log_line_of_a_sign_in_and_a_log_out_carries_a_token_a_cookie_a_username_or_an_email(
    context: BrowserContext,
    board: RunningBoard,
    person: PersonAtTheIssuer,
    issuer_call: APIRequestContext,
    caplog: pytest.LogCaptureFixture,
) -> None:
    person.claims = {**member_claims(username="anna-the-secret-name"), "email": "anna.secret@example.org"}
    caplog.set_level(logging.DEBUG)
    sign_in_as_a_member(context, board)
    logout_token = board.issuer.logout_token(person.subject)
    [callback_query] = person.callback_queries
    callback_values = parse_qs(callback_query)
    secrets = [
        logout_token,
        *callback_values["code"],
        *callback_values["state"],
        "anna-the-secret-name",
        "anna.secret@example.org",
        *(cookie.get("value", "") for cookie in context.cookies()),
        *board.issuer.issued_id_tokens,
        *board.issuer.refresh_tokens,
    ]
    issuer_call.post(f"{board.origin}{SIGN_IN_PATHS.backchannel_logout}", form={"logout_token": logout_token})

    lines = "\n".join(str(record.__dict__) for record in caplog.records)

    assert SIGN_IN_PATHS.callback in lines
    assert [secret for secret in secrets if secret in lines] == []
