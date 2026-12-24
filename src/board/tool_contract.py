"""What a program that calls `ask` or `report_waiting` shares with the centre: the tools' names, the argument that names
the place, the most entries a list of a report holds and the record of a report's answer. It stands below the web
adapter and imports no other module of Board, so a program on another machine can import it."""

from agents.turn import StrictModel

ASK = "ask"
REPORT_WAITING = "report_waiting"
PLACE_ARGUMENT = "place"
MOST_ENTRIES = 1_000


class ReportAnswer(StrictModel):
    """What the centre answers a report it kept: how many cards it removed."""

    removed: int
