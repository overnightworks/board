# A person's data

For whoever must know what Board holds about a person, how it exports that and what erasing the person removes and keeps.

Board holds a person's account (username, role and kind) and their sessions in its own Postgres, which a restart keeps. A card an agent account asks the centre keeps that account and the Keycloak ids of the people the card's turn reached (its listeners) and drew on (its concerned); the people routes list and erase a card that names the person, as its asking account, listener or concerned (its wide set). Board keeps one report per agent account that reports what still waits, the last one: when it came, what it could not cover (repositories and items) and the listeners and concerned of its call; the people routes list and erase a report by the same wide set. The centre's book of calls keeps, for as long as an agent's invitation stands, the ids of its owner and of the person who called it, and, for the span after a call ended without a seat, the id of the person who called; the next read after that span forgets them. The centre's seats keep, until the agent is sent away, its stay ends on a person's no or a list that is not valid, or its account goes, the Keycloak id of the agent's owner, beside the agent's name and the days its runner keeps what it remembers. Board also keeps the Keycloak id of each person admitted to an agent's stay, from the accept or her first centre read until the stay ends. Board shows a seated agent's name and the days its runner keeps what it remembers to everyone admitted to its stay, also to a person who may not send it away; a person who is refused learns only that an agent is there. Board's S3 bucket keeps the files of an account under `<keycloak id>/`, each named by the SHA-256 of its bytes, and the table `attachments` a row per file (digest, media type, size and upload time); nothing uploads one yet. The people routes list, count and erase all of these. An agent account's own book row and seat go with its account. A session's row holds the refresh token and the ID token in plain text, the account's light or dark choice and the session id only as its SHA-256; each read of the centre's agents rotates the refresh token, which stays session data. An admin's access token for the client `REALM_PEOPLE_CLIENT_ID` names (the platform's people caller; a member of the group `REALM_ADMIN_GROUP` names or of one below it) downloads what Board holds about one person at `GET /api/admin/people/<keycloak id>/export` and erases that person at `DELETE /api/admin/people/<keycloak id>`, each by the person's Keycloak id compared exactly. webauth serves both routes; without that setting neither exists. The shape of `export.json` and of both erasure bodies is the fleet's shared people contract (`docs/people.md` in the platform repository, which owns it).

Board admits only that client's access token, not a browser session, so a signed-in browser cannot call either route; a token of another client, or of a person outside the admin group, is refused. A call never creates an account.

## Export

- **Listed:** the account's username, role and kind (`person` or `agent`), each session's start, end, language and light or dark choice, each file's row under `data.attachments`, every object under the person's prefix as a file `files/<digest>` of the download, an object without a row included, and each card that names the person: the card as sent with its repository, item, hash, desk and day, and whether the person is its asker, a listener or concerned, and each report that names her under `data.card_reports`, with its time, what it could not cover and the same three roles. From the centre, each key only when something is listed:
  - `invitations`: each open invitation the person owns or sent, with whether she owns it, whether she sent it and when it ends;
  - `ended_calls`: each call that ended without a seat and was told to her, with its outcome and time;
  - `admissions`: each stay she is admitted to, by its generation;
  - `stays`: each stay of an agent whose seat names her as owner, with the agent's name, the days its runner keeps what it remembers and the stay's generation;
  - for an agent account, `book_entry` when its entry holds something (the epoch, the invitation's end or the ended call's outcome and time, without the people in them) and `seat` (name, keep days, generation).
- **Withheld, only counted:** session ids, refresh tokens and ID tokens (secrets), and the other people the listed cards name, the asking account included (`card_people`, reason `others`, each counted once per card), those the listed reports name (`card_report_people`, once per report), and the other accounts the centre's listed items name besides the subject (`centre_accounts`, reason `others`, each counted once per item): an invitation names its agent, owner and inviter, an ended call its agent, an admission its agent and the stay's owner, an owned stay its agent and the admitted people, an agent's own entry the people its call names, and its seat its owner and the admitted people.
- **Unknown id:** an id Board holds nothing of answers an empty export (empty `data`, `files` and `withheld`) and creates nothing; one without an account but with objects under its prefix gets them, as it is counted and erased.

## Erasure

`?dry_run=true` changes nothing and answers what a real run would do. `kinds` lists, in this order:
- `session`;
- `account` (0 or 1);
- `card`: every card whose wide set holds the person or that the person's account asked;
- `card_report`: every report whose wide set holds the person, her own account's included;
- `attachment`: the objects under the person's prefix, not the rows;
- `admission`: each stay the person is admitted to;
- `ended_call`: each other agent's entry whose ended call was told to her;
- `book_entry`: an agent account's own entry, counted only when it holds an epoch above 0, an invitation or an ended call, since a bare row equals no row;
- `seat`: an agent account's own seat (0 or 1).

`affects_others` lists only the kinds that are not zero:
- `card` with the action `delete`: the cards that another account asked, which that account loses;
- `card_report` with the action `delete`: the reports of another account, which that account loses;
- `invitation` with the action `end`: each other agent's entry whose open invitation she owns or sent, once per entry, and an agent account's own open invitation;
- `stay` with the action `end`: each stay of an agent whose seat names her as owner, and an agent account's own stay. An agent account's seat is its own data and counts as `seat`; the stay is what ends for its owner and the admitted people, and counts as `stay`.

It is empty when there are none.

A real run first lets webauth end the person's sessions in one sign-in entry and then, in a second one, in one transaction:
1. takes the person off the centre's book as one act of the centre's frame: it locks the entries of the agents whose rows name her, of an agent account that is erased itself and of every seated agent, in one ordered call; ends each stay she owns, or that the erased agent holds, as a send-away does (seat removed, epoch raised once, the stay's admissions gone); and forgets the invitations she owns or sent and the calls told to her (an invitation she owns ends owner-away for its other inviter, as the frame settles any entry whose owner holds no live session, and the epoch stays);
2. deletes the cards that name her, since an account that asked a card cannot go while the card stays, and then the reports that name her;
3. deletes the account, which takes her admissions, the rows of her files, any session that arose between the two entries, and an agent account's own row and seat with it (`ON DELETE CASCADE`).

Then, after that transaction committed, it empties her prefix in the bucket; the objects go last because a transaction that failed would leave rows whose bytes are gone, while the prefix keeps the files findable. A bucket that fails there answers 500 with the counts of what went and an empty `leftover`, and a repeat finishes. If both answers to one delete call were lost, the count of `attachment` is a lower bound. Two erasures of one person that run at once may both count an object, since the bucket also confirms the delete of a key already gone, so the count can also be too high.

Each entry holds the lock every sign-in, logout and token admission of every pod takes, so those wait while it runs, including while the second one waits for the book's row locks; each wait is bounded by 5 seconds, after which the erasure answers webauth's plain 500 with the sessions already ended, and a repeat finishes. After the commit the standing of each agent whose standing the erase changed is signalled, and the window of every other seated agent when the erase ended a stay; the erased account is not. A person who was only admitted leaves the windows without a signal, as at a sign-out. An agent whose account is erased is not listed, even while its listen is open; its next admitted call creates the account again. Board runs no work for a person, so an erasure never answers 409. A database or bucket that cannot be reached before anything changed answers 503 for the export, the dry run and the real run alike; a bucket that refuses the call answers the plain 500, with nothing changed.

Keycloak's back-channel logout is not an erasure: it ends the person's sessions and keeps the account. After a real run the export is empty, and the person's cookie and token are refused until they sign in again, which creates a new account.

- **Removed at once:** every session of the person, refresh and ID tokens included, every card and report that names the person, whoever wrote it, every object and row of her files, her admissions, the invitations she owns or sent and the calls told to her (the entries keep their epoch), the stays of the agents she owns, an agent account's own book entry, seat and the admissions to its stay, and the account.
- **Nothing written back for an owner:** her erase ends her agent's stay, so it waits for a running ask or report and deletes what that wrote, and a later one is refused `not_held`.
- **Not counted and not erased:**
  - a card or report that names a person other than the agent's owner, written by a call that was in flight while her erase ran; her repeated erase removes it;
  - platform's list of who shares places with agents, which Board holds only in the process's memory and neither exports nor erases: the Keycloak ids of the accounts that said yes, of those with the public switch on (none today) and of the realm's agents, accounts that never used Board included. An erase before the first list ends the stays it is there to end and leaves the others;
  - an admission to a stay that was seated after the erase read the seats, which the account's cascade deletes uncounted and unwoken; and a call or an accept that names the account after the erase read the book, which fails the erasure at its key with the plain 500 or a deadlock abort, so that a repeat finishes it;
  - the `account.changed` log lines (`kind` `user_created`, `role_changed` or `backchannel_logout`) and webauth's request lines for the person's own earlier signed-in requests, which keep the person's Keycloak id as `sub` until the host's log period ends. The people routes' own lines name neither the person nor the caller;
  - the Redis, which keeps an agent account's lease beside its owner's Keycloak id and the agent's name: each admitted call of the agent renews them, and they stay until the lease lapses after the last call; the lease's log lines name the agent's account id, and the Redis is kept without a backup;
  - the database's backups, which keep the account until the platform's prune drops them (platform's `docs/people.md`, Backups, and its component's document); after a restore the erasure runs again.
