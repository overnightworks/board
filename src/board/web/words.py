# Generated from the catalogs by design-catalogs. Do not edit.
# fmt: off
from string import Formatter
from typing import TYPE_CHECKING, Final, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

type Key = Literal[
    'home.title',
    'brand.name',
    'nav.views',
    'agents.title',
    'agents.none',
    'agents.unread',
    'agents.seated',
    'decisions.title',
    'decisions.gap',
    'decisions.none',
    'decisions.unreported',
    'decisions.unreportedCards',
    'decisions.old',
    'decisions.incomplete',
    'decisions.recommended',
    'decisions.reason',
    'decisions.notice',
    'decisions.cost',
    'decisions.undo',
    'decisions.undoYes',
    'decisions.undoNo',
    'decisions.sameAsToday',
    'decisions.today',
    'logout.button',
    'error.read',
]
type Language = Literal[
    'de',
    'en',
]
type Category = Literal[
    'zero',
    'one',
    'two',
    'few',
    'many',
    'other',
]

SOURCE_LANGUAGE: Final[Language] = 'de'
LANGUAGES: Final[tuple[Language, ...]] = (
    'de',
    'en',
)
WORDS: Mapping[Language, Mapping[Key, str | Mapping[Category, str]]] = {
    'de': {
        'home.title': 'ACO Zentrale',
        'brand.name': 'HQ',
        'nav.views': 'Ansichten',
        'agents.title': 'Agenten',
        'agents.none': 'Gerade ist kein Agent hier, und keiner ist da, den du rufen kannst.',
        'agents.unread': 'Das konnte gerade nicht geladen werden. Board versucht es gleich noch einmal.',
        'agents.seated': 'Gerade hier',
        'decisions.title': 'Entscheidungen',
        'decisions.gap': 'Board erfährt deine Antworten noch nicht. Deine Agenten fragen dich weiterhin im Board auf deinem PC.',
        'decisions.none': 'Board hält keine Karte für dich',
        'decisions.unreported': 'Board hat noch keine Meldung über deine Karten bekommen.',
        'decisions.unreportedCards': 'Board weiß noch nicht, ob das alle deine Karten sind.',
        'decisions.old': 'Stand: {time}. Neuere Karten können fehlen. Bleibt das so, sieh unter „Agenten“ nach, ob du deinen Agenten neu rufen musst.',
        'decisions.incomplete': 'Unvollständig: {names}. Dort kann eine Karte fehlen oder schon beantwortet sein.',
        'decisions.recommended': 'Empfohlen',
        'decisions.reason': 'Warum',
        'decisions.notice': 'Das merkst du',
        'decisions.cost': 'Kosten',
        'decisions.undo': 'Zurücknehmen',
        'decisions.undoYes': 'Ja:',
        'decisions.undoNo': 'Nein:',
        'decisions.sameAsToday': 'Bleibt wie heute',
        'decisions.today': 'So ist es heute',
        'logout.button': 'Abmelden',
        'error.read': 'Das konnte nicht geladen werden. Bitte lade die Seite neu.',
    },
    'en': {
        'home.title': 'ACO Centre',
        'brand.name': 'HQ',
        'nav.views': 'Views',
        'agents.title': 'Agents',
        'agents.none': 'No agent is here right now, and there is none you can call.',
        'agents.unread': 'This could not be loaded just now. Board will try again in a moment.',
        'agents.seated': 'Here now',
        'decisions.title': 'Decisions',
        'decisions.gap': 'Board does not learn your answers yet. Your agents still ask you in the board on your PC.',
        'decisions.none': 'Board holds no card for you',
        'decisions.unreported': 'Board has not had a report about your cards yet.',
        'decisions.unreportedCards': 'Board does not know yet whether these are all your cards.',
        'decisions.old': 'As of {time}. Newer cards may be missing. If this stays so, look under “Agents” to see whether you need to call your agent again.',
        'decisions.incomplete': 'Incomplete: {names}. A card may be missing there or already be answered.',
        'decisions.recommended': 'Recommended',
        'decisions.reason': 'Why',
        'decisions.notice': 'What you notice',
        'decisions.cost': 'Costs',
        'decisions.undo': 'Undo',
        'decisions.undoYes': 'Yes:',
        'decisions.undoNo': 'No:',
        'decisions.sameAsToday': 'Same as today',
        'decisions.today': 'As it is today',
        'logout.button': 'Log out',
        'error.read': 'This could not be loaded. Please reload the page.',
    },
}


def plural_category(language: Language, count: int) -> Category:
    n = abs(count)
    match language:
        case 'de':
            if (n == 1):
                return 'one'
            return 'other'
        case 'en':
            if (n == 1):
                return 'one'
            return 'other'


def _check_count(key: Key, name: str, count: object, /) -> int:
    if isinstance(count, bool) or not isinstance(count, int):
        raise TypeError(f'{key!r}: the gap {name!r} takes an integer, not {count!r}')
    return count


def _sentence(language: Language, key: Key, values: Mapping[str, str | int], /) -> str:
    if language not in WORDS:
        raise KeyError(f'unknown language {language!r}; the languages are {list(LANGUAGES)}')
    if key not in WORDS[language]:
        family: str = key.rpartition('.')[0]
        is_family = any(name == family and not isinstance(entry, str) for name, entry in WORDS[language].items())
        hint = f'; a plural family is named by its family key {family!r}' if is_family else ''
        raise KeyError(f'unknown key {key!r}{hint}')
    words = WORDS[language][key]
    raw_count = values.get('count')
    count = None if raw_count is None else _check_count(key, 'count', raw_count)
    if isinstance(words, str):
        sentence, counted = words, False
    elif count is None:
        raise TypeError(f'{key!r} is a plural family: pass count')
    else:
        category = plural_category(language, count)
        sentence, counted = words[category], True
    named = {name for _, name, _, _ in Formatter().parse(sentence) if name is not None}
    # A family's sentence may leave out the count.
    unknown = values.keys() - named - ({'count'} if counted else set())
    if missing := named - values.keys():
        raise TypeError(f'{key!r} in {language!r} is missing the gaps {sorted(missing)}')
    if unknown:
        raise TypeError(f'{key!r} in {language!r} has no gaps {sorted(unknown)}')
    return sentence.format(**values)


def text(language: Language, key: Key, /, *, count: int | None = None, **gaps: str) -> str:
    return _sentence(language, key, gaps if count is None else {**gaps, 'count': count})
