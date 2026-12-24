"""What a program that calls `ask` or `report_waiting` shares with the centre: the tools' names, the argument that names
the place, the argument of `ask` that holds its card's hash and what `ask` answers another hash, the most entries a list
of a report holds, the record of a report's answer and how long a report stays fresh. It stands below the web adapter
and imports no other module of Board, so a program on another machine can import it."""

from datetime import timedelta

from agents.turn import StrictModel

ASK = "ask"
REPORT_WAITING = "report_waiting"
PLACE_ARGUMENT = "place"
CARD_HASH_ARGUMENT = "card_hash"
CARD_HASH_DIFFERS = "The centre's hash of this card differs from card_hash, so the card was not kept."
MOST_ENTRIES = 1_000
# After this long without a report, what the centre knows of a person's cards counts as old.
REPORT_FRESH_FOR = timedelta(minutes=6)


class ReportAnswer(StrictModel):
    """What the centre answers a report it kept: how many cards it removed."""

    removed: int
