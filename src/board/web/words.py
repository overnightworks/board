# Generated from the catalogs by design-catalogs. Do not edit.
# fmt: off
from collections.abc import Mapping
from string import Formatter
from typing import Final, Literal, TypedDict, cast

type Key = Literal[
    'home.title',
    'home.lead',
    'logout.button',
]
type MessageKey = Literal[
    'home.title',
    'home.lead',
    'logout.button',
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
        'home.lead': 'Board wird die gehostete Zentrale für Entscheidungen, Rollen und Sitzungen, die aco bedient.',
        'logout.button': 'Abmelden',
    },
    'en': {
        'home.title': 'ACO Centre',
        'home.lead': 'Board will be the hosted centre for decisions, roles and sessions that aco serves.',
        'logout.button': 'Log out',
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


def _sentence(language: Language, key: Key, values: Mapping[str, str | int], /) -> str:
    if language not in WORDS:
        raise KeyError(f'unknown language {language!r}; the languages are {list(WORDS)}')
    if key not in WORDS[language]:
        family = key.rpartition('.')[0]
        is_family = any(name == family and not isinstance(entry, str) for name, entry in WORDS[language].items())
        hint = f'; a plural family is named by its family key {family!r}' if is_family else ''
        raise KeyError(f'unknown key {key!r}{hint}')
    words = WORDS[language][key]
    count = values.get('count')
    if isinstance(words, str):
        sentence, counted = words, False
    elif not isinstance(count, int):
        raise TypeError(f'{key!r} is a plural family: pass count')
    else:
        sentence, counted = words.get(plural_category(language, count), words['other']), True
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


_MARKED_KEYS: Final[frozenset[str]] = frozenset()


class Message(TypedDict):
    """The token of a text for a person: a catalog key and its values."""

    key: MessageKey
    values: dict[str, str | int]


def _check_values(key: Key, values: Mapping[str, str | int], /) -> None:
    for name, value in values.items():
        if not isinstance(cast('object', name), str):
            raise TypeError(f'{key!r}: the gap name {name!r} is no string')
        if name == 'count':
            if isinstance(value, bool) or not isinstance(value, int):
                raise TypeError(f'{key!r}: the gap {name!r} takes an integer, not {value!r}')
        elif not isinstance(value, str):
            raise TypeError(f'{key!r}: the gap {name!r} takes a string, not {value!r}')


def message(key: MessageKey, /) -> Message:
    return message_of(key, {})


def _check_shape(key: object, values: object, shown: object, /) -> None:
    if not isinstance(key, str) or not isinstance(values, Mapping):
        raise TypeError(f'a message is a key and its values, not {shown!r}')


def message_of(key: MessageKey, values: Mapping[str, str | int], /) -> Message:
    _check_shape(key, values, (key, values))
    if key in _MARKED_KEYS:
        raise TypeError(f'{key!r} has a marked part, which a message does not carry')
    _check_values(key, values)
    _sentence(SOURCE_LANGUAGE, key, values)
    return {'key': key, 'values': dict(values)}


def _check_message(message: object, /) -> None:
    shown: object = message
    row: Mapping[object, object] = cast('Mapping[object, object]', message) if isinstance(message, Mapping) else {}
    _check_shape(row.get('key'), row.get('values'), shown)


def message_text(language: Language, message: Message, /) -> str:
    _check_message(message)
    _check_values(message['key'], message['values'])
    return _sentence(language, message['key'], message['values'])
