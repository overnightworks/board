"""Board's tables as one `MetaData`: the accounts, the centre's seats, the cards asked at the centre and webauth's
session table. The migrations write the same tables out literally; the drift test in `tests/store` compares them, so a
webauth release that changes its table fails there. The accounts, seats and cards tables are Board's own."""

from sqlalchemy import BigInteger, CheckConstraint, Column, Date, DateTime, ForeignKey, MetaData, Table, Text, func
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from webauth.postgres import session_table

metadata = MetaData()

accounts = Table(
    "accounts",
    metadata,
    # The issuer's `sub`, compared byte for byte.
    Column("id", Text, primary_key=True),
    Column("username", Text, nullable=False),
    Column("role", Text, nullable=False),
    Column("kind", Text, nullable=False),
    CheckConstraint("kind IN ('person', 'agent')", name="accounts_kind_is_a_kind"),
)

sessions = session_table(metadata, accounts.c.id)

centre_seats = Table(
    "centre_seats",
    metadata,
    Column("account_id", Text, ForeignKey(accounts.c.id, ondelete="CASCADE"), primary_key=True),
    # The stay's generation, which names the run of lines the window belongs to.
    Column("generation", Text, nullable=False),
)

cards = Table(
    "cards",
    metadata,
    Column("repository", Text, primary_key=True),
    Column("item", BigInteger, primary_key=True),
    # aco's hash of the card; the asking desk and day never enter it.
    Column("card_hash", Text, primary_key=True),
    Column("asked_by", Text, nullable=False),
    Column("asked_on", Date, nullable=False),
    # The card as the agent sent it.
    Column("card", JSONB, nullable=False),
    Column("received_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # The agent account that asked; an account that keeps a card is not erased until the card is.
    Column("account_id", Text, ForeignKey(accounts.c.id, ondelete="RESTRICT"), nullable=False),
    # The ids of the people the turn's words reached and of every other person the request drew on.
    Column("listeners", ARRAY(Text), nullable=False),
    Column("concerned", ARRAY(Text), nullable=False),
)
