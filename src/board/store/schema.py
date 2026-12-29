"""Board's tables as one `MetaData`: the accounts, the centre's seats, the people admitted to each seat's stay, the
centre's book of calls, the cards asked at the centre, the last report of each asking account, the files kept of an
account, the release floor and webauth's session table. The migrations write the same tables out literally; the drift
tests in `tests/store` compare their tables, columns, keys, key options and check constraints, and a webauth release
that changes its table fails there. The accounts, seats, admissions, book, cards, card reports, attachments and release
floor tables are Board's own."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    Table,
    Text,
    func,
    true,
)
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

# One row per agent account seated at the centre, which only the book's act writes. The agent's row goes with its
# account. A person's erase ends the stays she owns first, so the key that restricts the owner's account is the backstop
# for a seat written after the erase read the seats.
centre_seats = Table(
    "centre_seats",
    metadata,
    Column("account_id", Text, ForeignKey(accounts.c.id, ondelete="CASCADE"), primary_key=True),
    # The stay's generation, which names the run of lines the window belongs to.
    Column("generation", Text, nullable=False),
    # The owner and the name the agent's lease carried at its accept.
    Column("owner_account_id", Text, ForeignKey(accounts.c.id, ondelete="RESTRICT"), nullable=False),
    Column("name", Text, nullable=False),
    # How many days the agent's runner keeps what it remembers of its stay, when it named a period; a signed 32-bit
    # integer, the largest period agents' `LARGEST_KEEP_DAYS` allows.
    Column("keep_days", Integer),
    CheckConstraint("keep_days >= 1", name="centre_seats_keep_days_is_a_day_or_more"),
)

# One row per person admitted to the stay a seat is. A seat row is never updated, so it is exactly one stay: the row
# goes with the seat, which a send-away, the end of a stay and the agent's erase delete, and with the person's account.
centre_admissions = Table(
    "centre_admissions",
    metadata,
    Column("agent_account_id", Text, ForeignKey(centre_seats.c.account_id, ondelete="CASCADE"), primary_key=True),
    Column("person_account_id", Text, ForeignKey(accounts.c.id, ondelete="CASCADE"), primary_key=True),
)

# One row per agent account: its removal epoch and either an open invitation or the call that last ended without a
# seat, never both. The agent's row goes with its account; an account that an invitation or an ended call names, as the
# owner or the inviter, is erased only after the people erase has made the row forget the call; the restricting keys are
# the backstop for a call written after the erase read the rows that name the account.
centre_book = Table(
    "centre_book",
    metadata,
    Column("agent_account_id", Text, ForeignKey(accounts.c.id, ondelete="CASCADE"), primary_key=True),
    Column("epoch", Integer, nullable=False, server_default="0"),
    Column("invitation_id", Text),
    Column("invitation_expires_at", DateTime(timezone=True)),
    Column("invitation_owner_id", Text, ForeignKey(accounts.c.id, ondelete="RESTRICT")),
    # Where the invitation judges its owner's presence.
    Column("invitation_bound_to", Text),
    Column("invitation_inviter_id", Text, ForeignKey(accounts.c.id, ondelete="RESTRICT")),
    Column("ended_inviter_id", Text, ForeignKey(accounts.c.id, ondelete="RESTRICT")),
    # The value of agents' `CallOutcome`; the read fails loud on one it does not know.
    Column("ended_outcome", Text),
    Column("ended_at", DateTime(timezone=True)),
    CheckConstraint("epoch >= 0", name="centre_book_epoch_is_not_negative"),
    CheckConstraint(
        "num_nonnulls(invitation_id, invitation_expires_at, invitation_owner_id, invitation_bound_to,"
        " invitation_inviter_id) IN (0, 5)",
        name="centre_book_invitation_is_whole",
    ),
    CheckConstraint(
        "num_nonnulls(ended_inviter_id, ended_outcome, ended_at) IN (0, 3)", name="centre_book_ended_call_is_whole"
    ),
    CheckConstraint(
        "invitation_id IS NULL OR ended_outcome IS NULL", name="centre_book_holds_an_invitation_or_an_ended_call"
    ),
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

# One row per account that asks cards: its last report of what still waits, with the steps it reported. A person's
# erase deletes and counts the rows that name her first, so the cascade is the backstop.
card_reports = Table(
    "card_reports",
    metadata,
    Column("account_id", Text, ForeignKey(accounts.c.id, ondelete="CASCADE"), primary_key=True),
    Column("reported_at", DateTime(timezone=True), nullable=False),
    # What the report could not cover, a repository or one item of it: the entries as sent, then each repository Board
    # adds because the report did not read it and the account still holds a card or a kept step of it that names the
    # report's people.
    Column("incomplete", JSONB, nullable=False),
    # The ids of the people the turn's words reached and of every other person the request drew on.
    Column("listeners", ARRAY(Text), nullable=False),
    Column("concerned", ARRAY(Text), nullable=False),
    # The steps the report carried and the report's time, both empty for a report without steps. They are the row's
    # own only while that time equals `reported_at`: a writer that knows neither column leaves them behind.
    Column("steps", JSONB(none_as_null=True)),
    Column("steps_reported_at", DateTime(timezone=True)),
    CheckConstraint("num_nonnulls(steps, steps_reported_at) IN (0, 2)", name="card_reports_steps_are_whole"),
)

# One row per file of an account whose bytes the bucket keeps under `<account id>/<digest>`; the row goes with its
# account.
attachments = Table(
    "attachments",
    metadata,
    Column("account_id", Text, ForeignKey(accounts.c.id, ondelete="CASCADE"), primary_key=True),
    # The SHA-256 of the file's bytes in hex.
    Column("digest", Text, primary_key=True),
    Column("media_type", Text, nullable=False),
    Column("bytes", BigInteger, nullable=False),
    Column("uploaded_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    CheckConstraint("digest ~ '^[0-9a-f]{64}$'", name="attachments_digest_is_a_sha256"),
    CheckConstraint("bytes > 0", name="attachments_bytes_is_positive"),
)

# One row, which only a migration writes, in the transaction that changes the schema: the revision an image must have
# among its own migrations to run on a schema that a newer image migrated.
release_floor = Table(
    "release_floor",
    metadata,
    Column("only_row", Boolean, primary_key=True, server_default=true()),
    Column("revision", Text, nullable=False),
    CheckConstraint("only_row", name="release_floor_is_one_row"),
)
