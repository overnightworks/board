# A person's data

For whoever must know what Board holds about a person, how it exports that and what erasing the person removes and keeps.

Board holds a person's account (username, role and kind) and their sessions in its own Postgres, which a restart keeps. A card an agent account asks the centre keeps that account and the Keycloak ids of the people the card's turn reached (its listeners) and drew on (its concerned), which the people routes neither list nor erase; erasing an account that keeps a card fails. A session's row holds the refresh token and the ID token in plain text and the session id only as its SHA-256. An admin's access token for the client `REALM_PEOPLE_CLIENT_ID` names (the platform's people caller; a member of the group `REALM_ADMIN_GROUP` names or of one below it) downloads what Board holds about one person at `GET /api/admin/people/<keycloak id>/export` and erases that person at `DELETE /api/admin/people/<keycloak id>`, each by the person's Keycloak id compared exactly. webauth serves both routes; without that setting neither exists. The shape of `export.json` and of both erasure bodies is the fleet's shared people contract (`docs/people.md` in the platform repository, which owns it).

Board admits only that client's access token, not a browser session, so a signed-in browser cannot call either route; a token of another client, or of a person outside the admin group, is refused. A call never creates an account.

## Export

- **Listed:** the account's username, role and kind (`person` or `agent`), and each session's start, end and language.
- **Withheld, only counted:** session ids, refresh tokens and ID tokens (secrets).
- **Unknown id:** an id Board does not know answers an empty export (empty `data`, `files` and `withheld`) and creates nothing.

## Erasure

`?dry_run=true` changes nothing and answers what a real run would do. `kinds` lists `session` first, then `account` (0 or 1); `affects_others` is empty, since Board keeps nothing of one person that another keeps.

A real run first lets webauth end the person's sessions in one sign-in entry and then deletes the account in a second one; each entry holds the lock every sign-in, logout and token admission of every pod takes, so those wait while it runs. A session that arose between the two entries goes with the account (`ON DELETE CASCADE`). Board runs no work for a person, so an erasure never answers 409. A database that cannot be reached before anything changed answers 503 for the export, the dry run and the real run alike.

Keycloak's back-channel logout is not an erasure: it ends the person's sessions and keeps the account. After a real run the export is empty, and the person's cookie and token are refused until they sign in again, which creates a new account.

- **Removed at once:** every session of the person, refresh and ID tokens included, and the account.
- **Not counted and not erased:**
  - the `account.changed` log lines (`kind` `user_created`, `role_changed` or `backchannel_logout`) and webauth's request lines for the person's own earlier signed-in requests, which keep the person's Keycloak id as `sub` until the host's log period ends. The people routes' own lines name neither the person nor the caller;
  - the database's backups, which keep the account until the platform's prune drops them (platform's `docs/people.md`, Backups, and its component's document); after a restore the erasure runs again.
