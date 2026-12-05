"""Board's tables as one `MetaData`: the accounts, the centre's seats and webauth's session table. The migrations write
the same tables out literally; the drift test in `tests/store` compares them, so a webauth release that changes its
table fails there. The accounts and seats tables are Board's own."""

from sqlalchemy import CheckConstraint, Column, ForeignKey, MetaData, Table, Text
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
