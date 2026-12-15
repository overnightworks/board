"""A person's part of the centre's book, for the people routes: which rows of the book and seats name her, counted the
same way for a dry run and a real one, listed in her export, and taken off the book by an erase.

The erase is one more act of the centre's frame. It locks, in the frame's one ordered call, the agents whose rows name
the person, an agent account that is erased itself and every seated agent, ends each stay the person owns or an erased
agent holds as a send-away does, forgets the invitations and told calls that name her, and lets her admissions and an
erased agent's own row and seat go with the account, which the store deletes in the same transaction. The act never
names a person, so no row of the book is written under a person's account."""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Protocol

from agents.calling import BookEntry
from webauth.ports import (
    AccountKind,
    HeldExport,
    KindCount,
    OthersAction,
    OthersCount,
    PersonCounts,
    Withheld,
    WithheldReason,
)

from board.web.centre import CentreBook, close, end_stay, settle_locked

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from agents.calling import EndedCall, OpenInvitation
    from webauth.ports import ExportValue

    from board.web.centre import Change, Seat, Snapshot

ADMISSION_KIND = "admission"
ENDED_CALL_KIND = "ended_call"
BOOK_ENTRY_KIND = "book_entry"
SEAT_KIND = "seat"
INVITATION_KIND = "invitation"
STAY_KIND = "stay"
CENTRE_ACCOUNTS_KIND = "centre_accounts"

# A row that holds nothing is the same as no row: the book reads a missing row as this entry.
NO_ENTRY = BookEntry(epoch=0)


class PeopleBook(CentreBook, Protocol):
    """The centre's book with the two reads of a person's part that take no lock: `naming` reads the entry of each
    agent whose row names the person, `keep_days_of` the days each seated agent's runner keeps what it remembers."""

    def naming(self, person: str) -> Mapping[str, BookEntry]: ...

    def keep_days_of(self, agents: Collection[str]) -> Mapping[str, int | None]: ...


def _invitation_naming(entry: BookEntry, person: str) -> OpenInvitation | None:
    """The entry's open invitation when `person` owns or sent it."""
    invitation = entry.invitation
    return invitation if invitation is not None and person in (invitation.owner, invitation.inviter) else None


def _call_told_to(entry: BookEntry, person: str) -> EndedCall | None:
    """The entry's ended call when `person` is the one it was told to."""
    ended = entry.ended_call
    return ended if ended is not None and ended.inviter == person else None


def _holds_a_stay(agent: str, seat: Seat, subject: str) -> bool:
    """Whether the erase ends the stay: the subject owns it or is the agent that holds it."""
    return agent == subject or seat.owner == subject


def centre_counts(subject: str, entries: Mapping[str, BookEntry], seats: Mapping[str, Seat]) -> PersonCounts:
    """What the book and the seats hold about `subject`, over the `entries` of the agents whose rows may name her (her
    own among them when she is an agent) and every seat, which the dry run and the real run read alike. An agent's own
    entry counts as a `book_entry` only when it holds something, since an empty row equals no row."""
    own = entries.get(subject, NO_ENTRY)
    other_entries = [entry for agent, entry in entries.items() if agent != subject]
    invitations = sum(_invitation_naming(entry, subject) is not None for entry in other_entries) + (
        own.invitation is not None
    )
    stays = sum(_holds_a_stay(agent, seat, subject) for agent, seat in seats.items())
    return PersonCounts(
        kinds=(
            KindCount(ADMISSION_KIND, sum(subject in seat.admitted for seat in seats.values())),
            KindCount(ENDED_CALL_KIND, sum(_call_told_to(entry, subject) is not None for entry in other_entries)),
            KindCount(BOOK_ENTRY_KIND, int(own != NO_ENTRY)),
            KindCount(SEAT_KIND, int(subject in seats)),
        ),
        affects_others=tuple(
            OthersCount(kind, count, OthersAction.END)
            for kind, count in ((INVITATION_KIND, invitations), (STAY_KIND, stays))
            if count
        ),
    )


def centre_census(book: PeopleBook, subject: str) -> PersonCounts:
    """What a dry run counts: `centre_counts` over what the transaction reads with no lock."""
    return centre_counts(subject, {**book.naming(subject), subject: book.entry_unlocked(subject)}, book.seats())


def forgetting(entry: BookEntry, subject: str) -> BookEntry:
    """The entry with its invitation or ended call gone, the epoch kept, when either names `subject`."""
    return (
        BookEntry(epoch=entry.epoch) if _invitation_naming(entry, subject) or _call_told_to(entry, subject) else entry
    )


def _without(entries: Mapping[str, BookEntry], agent: str) -> Mapping[str, BookEntry]:
    return {key: entry for key, entry in entries.items() if key != agent}


def take_off_the_book(
    book: PeopleBook, subject: str, kind: AccountKind, snapshot: Snapshot, issuer: str
) -> tuple[PersonCounts, Change]:
    """The act of the erase of the account `subject` of `kind` in the transaction of `book`: the counts of what it
    takes off the book and what it changed, without the erased agent's own entry so that nothing wakes it, and with
    every seat so that the other seated agents' windows see it leave. A stay the end-of-stay check ended in the same act
    counts as it stood before the check and rises the epoch once."""
    named = [*book.naming(subject), *([subject] if kind is AccountKind.AGENT else [])]
    locked = settle_locked(book, named, snapshot, issuer)
    decided = {
        agent: end_stay(book, agent, locked.after[agent])
        for agent, seat in locked.seats.items()
        if _holds_a_stay(agent, seat, subject)
    }
    decided |= {agent: forgetting(entry, subject) for agent, entry in locked.after.items() if agent not in decided}
    change = close(book, locked, decided)
    counts = centre_counts(subject, locked.before, locked.seats_before)
    return counts, replace(change, before=_without(change.before, subject), after=_without(change.after, subject))


@dataclass(frozen=True)
class _Item:
    """One thing the export lists, and the accounts it names."""

    listed: dict[str, ExportValue]
    accounts: frozenset[str]


def _invitation_item(subject: str, agent: str, invitation: OpenInvitation) -> _Item:
    return _Item(
        {
            "as_owner": invitation.owner == subject,
            "as_inviter": invitation.inviter == subject,
            "expires_at": invitation.expires_at,
        },
        frozenset({agent, invitation.owner, invitation.inviter}),
    )


def _ended_call_item(agent: str, ended: EndedCall) -> _Item:
    return _Item({"outcome": ended.outcome.value, "at": ended.at}, frozenset({agent, ended.inviter}))


def _stay_item(agent: str, seat: Seat, keep_days: int | None) -> _Item:
    return _Item(
        {"name": seat.name, "keep_days": keep_days, "generation": seat.generation},
        frozenset({agent, *seat.admitted}),
    )


def _book_entry_item(entry: BookEntry) -> _Item:
    """An agent's own entry without the people in it."""
    listed: dict[str, ExportValue] = {"epoch": entry.epoch}
    accounts: set[str] = set()
    if (invitation := entry.invitation) is not None:
        listed["invitation"] = {"expires_at": invitation.expires_at}
        accounts |= {invitation.owner, invitation.inviter}
    if (ended := entry.ended_call) is not None:
        listed["ended_call"] = {"outcome": ended.outcome.value, "at": ended.at}
        accounts.add(ended.inviter)
    return _Item(listed, frozenset(accounts))


def _seat_item(seat: Seat, keep_days: int | None) -> _Item:
    return _Item(
        {"name": seat.name, "keep_days": keep_days, "generation": seat.generation},
        frozenset({seat.owner, *seat.admitted}),
    )


def _listed_items(
    subject: str, naming: Mapping[str, BookEntry], seats: Mapping[str, Seat], keep_days: Mapping[str, int | None]
) -> dict[str, list[_Item]]:
    """The lists of the export in which the book and the seats name the subject, each only when it lists something."""
    sections = {
        "invitations": [
            _invitation_item(subject, agent, invitation)
            for agent, entry in naming.items()
            if (invitation := _invitation_naming(entry, subject))
        ],
        "ended_calls": [
            _ended_call_item(agent, ended)
            for agent, entry in naming.items()
            if (ended := _call_told_to(entry, subject))
        ],
        "admissions": [
            _Item({"generation": seat.generation}, frozenset({agent, seat.owner}))
            for agent, seat in seats.items()
            if subject in seat.admitted
        ],
        "stays": [_stay_item(agent, seat, keep_days[agent]) for agent, seat in seats.items() if seat.owner == subject],
    }
    return {key: listed for key, listed in sections.items() if listed}


def _own_items(
    subject: str, entry: BookEntry, seats: Mapping[str, Seat], keep_days: Mapping[str, int | None]
) -> dict[str, _Item]:
    """An agent account's own entry, when it holds something, and its own seat."""
    items = {"book_entry": _book_entry_item(entry)} if entry != NO_ENTRY else {}
    return items | ({"seat": _seat_item(seats[subject], keep_days[subject])} if subject in seats else {})


def centre_export(book: PeopleBook, subject: str) -> HeldExport:
    """What the book and the seats hold about `subject`: the invitations she owns or sent, the calls she was told, the
    stays she is admitted to and the stays she owns, and for an agent account its own entry and seat. Each key is
    present only when something is listed; the other accounts the items name are counted once each per item as
    `centre_accounts` and never named."""
    seats = book.seats()
    keep_days = book.keep_days_of([agent for agent, seat in seats.items() if _holds_a_stay(agent, seat, subject)])
    listed = _listed_items(subject, book.naming(subject), seats, keep_days)
    own = _own_items(subject, book.entry_unlocked(subject), seats, keep_days)
    data: dict[str, ExportValue] = {key: [item.listed for item in items] for key, items in listed.items()}
    data |= {key: item.listed for key, item in own.items()}
    named = [item.accounts for items in listed.values() for item in items] + [item.accounts for item in own.values()]
    others = sum(len(accounts - {subject}) for accounts in named)
    return HeldExport(
        data=data, withheld=(Withheld(CENTRE_ACCOUNTS_KIND, others, WithheldReason.OTHERS),) if others else ()
    )
