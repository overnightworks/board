"""The Decisions view in Chromium, in each language at each standard width: the cards that name the signed-in person as
listener show as rows, a row opens in place to its problem and options and holds nothing to press, the page reads again
when it becomes visible, and a read after the session ended goes to sign-in. Above the list the page says how much
Board knows of the person's cards, one sentence for each state of her reports. Each setup of a language's run has an
asking agent, a listener and cards of its own, and each state of the reports a person and a reporting agent of its
own."""

import itertools
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal, TypedDict, cast
from urllib.parse import parse_qs, urlsplit
from urllib.request import DataHandler, OpenerDirector
from uuid import uuid4

import pytest
from design.testing import STANDARD_SIZES, assert_render_pass
from design.words import text as kit_text
from playwright.sync_api import expect
from webauth.ports import AccountKind

from board.host.sign_in import SIGN_IN_PATHS
from board.web.ask import OPTION_LETTERS
from board.web.words import SOURCE_LANGUAGE, WORDS, text
from tests.support.card import (
    ASKED_BY,
    ASKED_ON,
    CARD_REPOSITORY,
    PICTURE_CAPTION,
    PICTURE_TEXT,
    card,
    pictured_card,
)
from tests.support.issuer_in_browser import become
from tests.support.people import seed_account, seed_card, seed_report

if TYPE_CHECKING:
    from collections.abc import Iterator, Sequence

    from agents.turn import JsonObject
    from design.testing import Size
    from playwright.sync_api import BrowserContext, Locator, Page

    from board.web.words import Key, Language
    from tests.support.issuer_in_browser import RunningBoard, SignedInSessions
    from tests.support.scratch_database import ScratchDatabase

pytestmark = pytest.mark.e2e

PHONE, DESKTOP = STANDARD_SIZES
SIZES = pytest.mark.parametrize("size", STANDARD_SIZES, ids=lambda size: f"{size['width']}x{size['height']}")
# The database outlives a setup and a card is kept once, so every setup takes its items from a block no other one had.
item_blocks = itertools.count(1)


@dataclass(frozen=True)
class Items:
    """The items of the cards of one setup of a language's run; a card is kept once by its repository, item and hash."""

    first: int
    second: int
    late: int
    pictured: int
    plain: int
    full: int


@pytest.fixture(scope="module")
def items(language: Language) -> Items:
    first = 10 * next(item_blocks)
    return Items(first, first + 1, first + 2, first + 3, first + 4, first + 5)


@pytest.fixture(scope="module")
def asking_agent(board_database: ScratchDatabase, language: Language) -> str:
    """The agent account that asked the cards of this language's run."""
    account = f"agent-asking-{language}-{uuid4().hex}"
    seed_account(board_database, account, kind=AccountKind.AGENT)
    return account


@pytest.fixture(scope="module")
def listener(language: Language) -> str:
    return f"subject-decisions-{language}-{uuid4().hex}"


@pytest.fixture(scope="module")
def signed_in_context(
    sessions: SignedInSessions,
    board_database: ScratchDatabase,
    asking_agent: str,
    language: Language,
    listener: str,
    items: Items,
) -> Iterator[BrowserContext]:
    """The context of the listener, whom the kept cards of the run name, signed in."""
    for item in (items.first, items.second, items.plain):
        seed_card(board_database, asking_agent, item=item, listeners=[listener])
    seed_card(board_database, asking_agent, item=items.pictured, listeners=[listener], kept=pictured_card())
    seed_card(
        board_database,
        asking_agent,
        item=items.full,
        listeners=[listener],
        kept=pictured_card(option_count=len(OPTION_LETTERS)),
    )
    with sessions.context(listener, language) as context:
        yield context


def row_of(page: Page, item: int) -> Locator:
    return page.locator("details", has_text=f"{CARD_REPOSITORY}#{item}")


def drawing_of(source: str) -> str:
    """The markup of a picture's data URL, percent or base64 encoded; no other kind of URL can be opened."""
    opener = OpenerDirector()
    opener.add_handler(DataHandler())
    with opener.open(source) as drawing:
        return drawing.read().decode()


@SIZES
def test_a_kept_card_shows_as_a_row_with_its_desk_area_question_day_and_item(
    home: Page, language: Language, size: Size, items: Items
) -> None:
    home.set_viewport_size(size)
    row = row_of(home, items.first)
    asked = card()

    expect(home.get_by_role("heading", level=1)).to_have_text(text(language, "decisions.title"))
    expect(home.get_by_text(text(language, "decisions.gap"))).to_be_visible()
    expect(home.get_by_text(text(language, "decisions.none"))).to_have_count(0)
    expect(row.get_by_text(kit_text(language, "aiMark.label"), exact=True)).to_be_visible()
    expect(row.locator("summary")).to_contain_text(ASKED_BY)
    expect(row.locator("summary")).to_contain_text(str(asked["area"]))
    expect(row.locator("summary")).to_contain_text(str(asked["question"]))
    expect(row.locator("time")).to_have_attribute("datetime", ASKED_ON)
    expect(row_of(home, items.second)).to_be_visible()


@SIZES
def test_a_row_opens_in_place_to_its_problem_and_options_and_holds_nothing_to_press(
    home: Page, language: Language, size: Size, items: Items
) -> None:
    home.set_viewport_size(size)
    row = row_of(home, items.first)
    asked = card()
    first, second = cast("list[dict[str, str]]", asked["options"])

    row.locator("summary").click()

    expect(row.get_by_text(str(asked["problem"]))).to_be_visible()
    expect(row.get_by_text(str(first["name"])).first).to_be_visible()
    expect(row.get_by_text(str(second["name"])).first).to_be_visible()
    expect(row.get_by_text(text(language, "decisions.recommended"))).to_be_visible()
    expect(row.get_by_text(text(language, "decisions.sameAsToday")).last).to_be_visible()
    expect(row.get_by_text(str(asked["reason"]))).to_be_visible()
    expect(row.locator("button, form, input, a, select, textarea")).to_have_count(0)
    for kept_out in (asked["text"], first["effect"], first["contract"], second["effect"], second["contract"]):
        expect(home.get_by_text(str(kept_out))).to_have_count(0)


@SIZES
def test_an_opened_card_shows_its_pictures_as_images_with_their_captions(home: Page, size: Size, items: Items) -> None:
    home.set_viewport_size(size)
    row = row_of(home, items.pictured)
    asked = pictured_card()

    row.locator("summary").click()

    pictures = row.locator("img")
    expect(pictures).to_have_count(3)
    for index in range(3):
        picture = pictures.nth(index)
        expect(picture).to_have_attribute("src", re.compile(r"^data:image/svg\+xml[;,]"))
        expect(picture).to_be_visible()
        home.wait_for_function("image => image.complete && image.naturalWidth > 0", arg=picture.element_handle())
    for caption in (
        str(asked["caption"]),
        *(option["caption"] for option in cast("list[dict[str, str]]", asked["options"])),
    ):
        expect(row.get_by_text(caption)).to_be_visible()


def test_each_picture_shows_its_own_drawing_with_its_own_caption(home: Page, items: Items) -> None:
    row = row_of(home, items.pictured)
    asked = pictured_card()
    captions = [
        str(asked["caption"]),
        *(option["caption"] for option in cast("list[dict[str, str]]", asked["options"])),
    ]

    row.locator("summary").click()

    figures = row.locator("figure")
    expect(figures).to_have_count(len(captions))
    for index, (label, caption) in enumerate(zip(("today", "0", "1"), captions, strict=True)):
        figure = figures.nth(index)
        assert f"{PICTURE_TEXT}-{label}" in drawing_of(str(figure.locator("img").get_attribute("src")))
        expect(figure.get_by_text(caption, exact=True)).to_be_visible()


@SIZES
def test_named_pictures_stand_between_problem_and_options_in_one_row_on_desktop_and_one_per_line_on_a_phone(
    home: Page, language: Language, size: Size, items: Items
) -> None:
    home.set_viewport_size(size)
    row = row_of(home, items.pictured)
    asked = pictured_card()
    options = cast("list[dict[str, str]]", asked["options"])

    row.locator("summary").click()

    figures = row.locator("figure")
    expect(figures).to_have_count(3)
    names = [text(language, "decisions.today"), f"A · {options[0]['name']}", f"B · {options[1]['name']}"]
    for index, name in enumerate(names):
        expect(figures.nth(index).get_by_text(name, exact=True)).to_be_visible()
    boxes = [box for figure in figures.all() if (box := figure.bounding_box())]
    problem = row.get_by_text(str(asked["problem"])).bounding_box()
    first_option = row.get_by_role("listitem").first.bounding_box()
    assert problem
    assert first_option
    assert problem["y"] + problem["height"] <= min(box["y"] for box in boxes)
    assert max(box["y"] + box["height"] for box in boxes) <= first_option["y"]
    assert all(box["x"] + box["width"] <= size["width"] for box in boxes)
    if size == DESKTOP:
        assert len({box["y"] for box in boxes}) == 1
    else:
        assert len({box["y"] for box in boxes}) == len(boxes)


def test_the_most_pictures_a_card_can_carry_stand_in_one_row_on_the_desktop(home: Page, items: Items) -> None:
    home.set_viewport_size(DESKTOP)
    row = row_of(home, items.full)

    row.locator("summary").click()

    figures = row.locator("figure")
    expect(figures).to_have_count(len(OPTION_LETTERS) + 1)
    boxes = [box for figure in figures.all() if (box := figure.bounding_box())]
    assert len({box["y"] for box in boxes}) == 1
    assert max(box["x"] + box["width"] for box in boxes) <= DESKTOP["width"]


def test_in_the_dark_theme_each_picture_stands_on_a_light_tile(home: Page, items: Items) -> None:
    home.emulate_media(color_scheme="dark")
    row = row_of(home, items.pictured)

    row.locator("summary").click()

    pictures = row.locator("img")
    expect(pictures).to_have_count(3)
    for picture in pictures.all():
        tile = picture.evaluate("image => getComputedStyle(image).backgroundColor")
        red, green, blue, *alpha = (float(part) for part in re.findall(r"[\d.]+", tile))
        assert alpha in ([], [1.0]), tile
        assert 0.2126 * red + 0.7152 * green + 0.0722 * blue > 0.7 * 255, tile


def test_a_pictures_text_never_enters_the_page(home: Page, items: Items) -> None:
    row_of(home, items.pictured).locator("summary").click()
    expect(row_of(home, items.pictured).locator("img")).to_have_count(3)

    expect(home.get_by_text(PICTURE_TEXT)).to_have_count(0)
    assert PICTURE_TEXT not in home.locator("body").inner_text()
    expect(home.locator("svg", has_text=PICTURE_TEXT)).to_have_count(0)
    expect(home.get_by_text(PICTURE_CAPTION).first).to_be_visible()


def test_a_card_without_pictures_shows_no_picture_row(home: Page, items: Items) -> None:
    row = row_of(home, items.plain)

    row.locator("summary").click()

    expect(row.get_by_text(str(card()["problem"]))).to_be_visible()
    expect(row.locator("img, figure")).to_have_count(0)


@SIZES
def test_the_view_with_an_opened_row_passes_the_kits_render_pass(
    home: Page, language: Language, size: Size, items: Items
) -> None:
    home.set_viewport_size(size)
    row_of(home, items.first).locator("summary").click()
    row_of(home, items.pictured).locator("summary").click()
    expect(row_of(home, items.pictured).locator("img")).to_have_count(3)

    assert_render_pass(home, language=language, keys=WORDS[SOURCE_LANGUAGE], words=WORDS, user_content=[".cards"])


def test_a_card_kept_while_the_page_was_hidden_shows_when_the_page_becomes_visible(
    home: Page, board_database: ScratchDatabase, asking_agent: str, listener: str, items: Items
) -> None:
    become(home, "hidden")
    seed_card(board_database, asking_agent, item=items.late, listeners=[listener])
    become(home, "hidden")
    expect(row_of(home, items.late)).to_have_count(0)

    become(home, "visible")

    expect(row_of(home, items.late)).to_be_visible()


# Long enough ago to be old on any clock, at a minute that shows in every time zone of whole hours.
AN_OLD_REPORT = datetime(2026, 3, 4, 13, 45, tzinfo=UTC)
NOT_COVERED: tuple[JsonObject, ...] = ({"repository": "owner/personas"}, {"repository": "owner/quality", "item": 1409})
TIME_SHOWN = "TIME"


class Gaps(TypedDict, total=False, closed=True):
    """The values a sentence's gaps are filled with."""

    time: str
    names: str


@dataclass(frozen=True)
class Known:
    """What Board holds for one person, the report that names her and whether it holds a card for her, and `said`, the
    key of the sentence the page then shows above the list, if any, with its gaps."""

    said: Key | None
    report: Literal["none", "old", "fresh"]
    holds_card: bool
    not_covered: Sequence[JsonObject] = ()
    gaps: Gaps | None = None


def said_above_the_list(language: Language, known: Known, said: Key) -> re.Pattern[str]:
    """The whole of the sentence, in which a shown time stands for its day, year and minute."""
    sentence = re.escape(text(language, said, **(known.gaps or {})))
    return re.compile(f"^{sentence.replace(TIME_SHOWN, '.*4.*2026.*:45.*')}$")


@SIZES
@pytest.mark.parametrize(
    "known",
    [
        pytest.param(Known("decisions.unreported", "none", holds_card=False), id="never-reported-without-a-card"),
        pytest.param(Known("decisions.unreportedCards", "none", holds_card=True), id="never-reported-with-a-card"),
        pytest.param(
            Known("decisions.old", "old", holds_card=False, gaps={"time": TIME_SHOWN}), id="old-without-a-card"
        ),
        pytest.param(
            Known("decisions.old", "old", holds_card=True, not_covered=NOT_COVERED, gaps={"time": TIME_SHOWN}),
            id="old-with-a-card",
        ),
        pytest.param(
            Known(
                "decisions.incomplete",
                "fresh",
                holds_card=False,
                not_covered=NOT_COVERED,
                gaps={"names": "personas, quality#1409"},
            ),
            id="fresh-with-entries-without-a-card",
        ),
        pytest.param(
            Known(
                "decisions.incomplete",
                "fresh",
                holds_card=True,
                not_covered=NOT_COVERED,
                gaps={"names": "personas, quality#1409"},
            ),
            id="fresh-with-entries-with-a-card",
        ),
        pytest.param(Known("decisions.none", "fresh", holds_card=False), id="fresh-and-whole-without-a-card"),
        pytest.param(Known(None, "fresh", holds_card=True), id="fresh-and-whole-with-a-card"),
    ],
)
def test_the_page_says_above_the_list_how_much_board_knows_of_the_persons_cards(
    sessions: SignedInSessions,
    board: RunningBoard,
    board_database: ScratchDatabase,
    language: Language,
    size: Size,
    known: Known,
) -> None:
    subject = f"subject-knows-{uuid4().hex}"
    reporter = f"agent-reporting-{uuid4().hex}"
    item = 10 * next(item_blocks)
    seed_account(board_database, reporter, kind=AccountKind.AGENT)
    if known.holds_card:
        seed_card(board_database, reporter, item=item, listeners=[subject])
    if known.report != "none":
        reported_at = AN_OLD_REPORT if known.report == "old" else datetime.now(UTC)
        seed_report(
            board_database, reporter, listeners=[subject], incomplete=known.not_covered, reported_at=reported_at
        )
    with sessions.context(subject, language) as context:
        page = context.new_page()
        page.set_viewport_size(size)

        page.goto(board.origin)

        expect(page.get_by_role("heading", level=1)).to_be_visible()
        above = page.get_by_role("main").locator(".known")
        if known.said is None:
            expect(above).to_have_count(0)
        else:
            expect(above).to_have_text(said_above_the_list(language, known, known.said))
            expect(above.get_by_role("link")).to_have_count(0)
        if known.holds_card:
            row = row_of(page, item)
            expect(row).to_be_visible()
            if known.said is not None:
                sentence_box, row_box = above.bounding_box(), row.bounding_box()
                assert sentence_box
                assert row_box
                assert sentence_box["y"] + sentence_box["height"] <= row_box["y"]
        assert_render_pass(page, language=language, keys=WORDS[SOURCE_LANGUAGE], words=WORDS, user_content=[".cards"])


def test_a_page_that_reads_after_its_session_ended_goes_to_sign_in_with_the_page_as_its_return_address(
    sessions: SignedInSessions, board: RunningBoard, board_database: ScratchDatabase, language: Language
) -> None:
    subject = f"subject-decisions-ended-{language}"
    with sessions.context(subject, language) as context:
        page = context.new_page()
        page.goto(board.origin)
        expect(page.get_by_role("heading", level=1)).to_be_visible()
        with board_database.connect() as connection:
            connection.execute("DELETE FROM sessions WHERE account_id = %s", [subject])

        with page.expect_request(lambda request: urlsplit(request.url).path == SIGN_IN_PATHS.start) as start:
            become(page, "visible")

        assert parse_qs(urlsplit(start.value.url).query) == {SIGN_IN_PATHS.login_redirect.redirect_query_param: ["/"]}
