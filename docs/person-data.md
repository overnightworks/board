# A person's data

For whoever must know what Board holds about a person, how it exports that and what erasing the person removes and keeps.

Board holds a person's account (username, role and kind) and their sessions in its own Postgres, which a restart keeps. A card an agent account asks the centre keeps that account and the Keycloak ids of the people the card's turn reached (its listeners) and drew on (its concerned); the people routes list and erase a card that names the person, as its asking account, listener or concerned (its wide set). The centre's book of calls keeps, for as long as an agent's invitation stands, the ids of its owner and of the person who called it, and, for the span after a call ended without a seat, the id of the person who called; the next read after that span forgets them. The people routes neither list nor erase them: an account that a book row names is not erased while the row keeps it, so the erase of that account fails at its key, its sessions end, and the erase answers webauth's plain 500 (PEOPLE-11), which the dry run does not foresee. An agent account's own book row goes with its account and is not counted. A session's row holds the refresh token and the ID token in plain text and the session id only as its SHA-256; each read of the centre's agents rotates the refresh token, which stays session data. An admin's access token for the client `REALM_PEOPLE_CLIENT_ID` names (the platform's people caller; a member of the group `REALM_ADMIN_GROUP` names or of one below it) downloads what Board holds about one person at `GET /api/admin/people/<keycloak id>/export` and erases that person at `DELETE /api/admin/people/<keycloak id>`, each by the person's Keycloak id compared exactly. webauth serves both routes; without that setting neither exists. The shape of `export.json` and of both erasure bodies is the fleet's shared people contract (`docs/people.md` in the platform repository, which owns it).

Board admits only that client's access token, not a browser session, so a signed-in browser cannot call either route; a token of another client, or of a person outside the admin group, is refused. A call never creates an account.

## Export

- **Listed:** the account's username, role and kind (`person` or `agent`), each session's start, end and language, and each card that names the person: the card as sent with its repository, item, hash, desk and day, and whether the person is its asker, a listener or concerned.
- **Withheld, only counted:** session ids, refresh tokens and ID tokens (secrets), and the other people the listed cards name, the asking account included (`card_people`, reason `others`, each counted once per card).
- **Unknown id:** an id Board does not know answers an empty export (empty `data`, `files` and `withheld`) and creates nothing.

## Erasure

`?dry_run=true` changes nothing and answers what a real run would do. `kinds` lists `session` first, then `account` (0 or 1), then `card`: every card whose wide set holds the person or that the person's account asked. `affects_others` counts, as `card` with the action `delete`, those cards that another account asked, which that account loses; it is empty when there are none.

A real run first lets webauth end the person's sessions in one sign-in entry and then deletes the cards and the account in a second one, in one transaction, the cards first, since an account that asked a card cannot go while the card stays; each entry holds the lock every sign-in, logout and token admission of every pod takes, so those wait while it runs. A session that arose between the two entries goes with the account (`ON DELETE CASCADE`). Board runs no work for a person, so an erasure never answers 409. A database that cannot be reached before anything changed answers 503 for the export, the dry run and the real run alike.

Keycloak's back-channel logout is not an erasure: it ends the person's sessions and keeps the account. After a real run the export is empty, and the person's cookie and token are refused until they sign in again, which creates a new account.

- **Removed at once:** every session of the person, refresh and ID tokens included, every card that names the person, whoever asked it, and the account.
- **Not counted and not erased:**
  - the `account.changed` log lines (`kind` `user_created`, `role_changed` or `backchannel_logout`) and webauth's request lines for the person's own earlier signed-in requests, which keep the person's Keycloak id as `sub` until the host's log period ends. The people routes' own lines name neither the person nor the caller;
  - the Redis, which keeps an agent account's lease beside its owner's Keycloak id and the agent's name: each admitted call of the agent renews them, and they stay until the lease lapses after the last call; the lease's log lines name the agent's account id, and the Redis is kept without a backup;
  - the database's backups, which keep the account until the platform's prune drops them (platform's `docs/people.md`, Backups, and its component's document); after a restore the erasure runs again.
