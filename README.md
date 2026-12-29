# Board

Board is the hosted centre for decisions, roles and sessions that aco serves. It is the one place where its operator sees what the agents ask, answers, and sees which role works where. Today a member of its realm's login group signs in through the realm's issuer and everyone else is stopped at the no-access page; the pages behind the sign-in show his Decisions view and the agents he can call, in German and English, and the centre itself is built on this skeleton.

## Quick start

You need Python 3.15, [uv](https://docs.astral.sh/uv/), Node and [pnpm](https://pnpm.io/), a Postgres whose URL and password file the settings below name, a Redis whose URL they name too (`redis://localhost:6379/0` for a local one), a bucket in an S3 store that the settings and a credentials file name, and an OpenID Connect realm that is reachable over https: point `BOARD_OIDC_ISSUER` at it and name the two secret files and the realm's names, which `board serve` reads and `make run` runs. `BOARD_SHARING_LIST_URL` names the list of who shares places with agents; where nobody serves one, as on a workstation, name any http address with a path, such as `http://127.0.0.1:9/sharing.json`, and sign-in and the Decisions view work while the Agents view and `/mcp` stay unavailable.

```sh
make install   # the Python dependencies
make run       # builds the page, migrates the database, then serves it at http://127.0.0.1:8000, which BOARD_PUBLIC_ORIGIN names
```

Board's server has two commands:

- `board migrate` brings the database to the schema of this image, and changes nothing on a database that is there, nor on one a newer image migrated that this image may still run on; runs at once wait for one another. It refuses a newer one this image may not run on, and a revision it does not know that nothing in the database can judge. It reads only the database settings.
- `board serve` signs people in and serves the built pages at `/` and `/agents`, `GET /api/account`, `GET /api/cards`, `GET /api/steps`, `GET /api/centre/agents`, `POST /api/centre/agents/{key}/call`, `POST /api/centre/agents/{key}/send-away`, the signed-out page at `GET /login`, the no-access page at `GET /no-access`, `GET /health` and `GET /health/live` on `127.0.0.1` at port 8080; `BOARD_HOST` or `--host` (which wins) and `--port` say otherwise. webauth serves `/auth/start`, `/auth/callback`, `/logout`, `/auth/backchannel-logout` and the session probe `GET /auth/session`. Without a session a browser is sent to `/auth/start` and a call to the API gets 401; only the sign-in pages, their files and the two health paths are public. A person who is not in the login group lands on the no-access page and holds no session. It refuses to start on a database that is behind the image's schema, that a newer image migrated past what this one may run on, that is at an unknown revision nothing in it can judge, or that does not answer, on a Redis that does not confirm the front's subscription, on an issuer whose discovery document cannot be read, on a secret file that is missing, empty or unreadable, and without the page build that `make frontend` writes. `/health` is the readiness path: it answers 200 while the database answers and 503 while it does not. `/health/live` is the liveness path: it answers 200 while the process serves requests, the MCP front hears its changes, its leases lapse and the sharing list is still fetched, and 503 once one of these is dead, which only a fault no reconnect heals makes it; an outage of the database, the Redis or the list does not restart the pod. Neither path redirects, with or without a trailing slash.

`board-messenger` is the other program: it keeps an agent account reachable at Board by minting the account's token, listening at `/mcp`, accepting every call and logging whether its seat stands, and while it sits it reads from `aco` about every two minutes which cards and steps wait on the account's owner and reports them, for him alone. It runs on his PC, once per account, under a user unit of the platform's, which needs `aco` and `gh` on its `PATH`, the forge login and aco's configuration and state directories, and starts it again after a failure, no sooner than 60 seconds later. It waits out an outage itself and ends with one line per cause on anything it cannot wait out. Release the server first: a Board that cannot keep a card by its hash gets no report, and one whose report takes no steps gets the report without them. A checkout that left aco's root or was renamed keeps its cards and steps at Board, named as not covered, until it is back; after a rename the same cards and steps show twice. With more entries than one list of a report holds, nothing is reported.

The pages speak the language your account names, which the issuer's locale claim gave at sign-in and which a changed locale shows after the next sign-in, else the language your browser asks for, German when it asks for none Board offers. The Decisions view at `/` lists, read-only and oldest first, the cards its agents asked that name you as a listener and opens each in place to its problem and options; it does not yet learn your answers. The Agents view at `/agents` shows the agents you may call to the centre or send away, and one tap does it; below that it shows which agents are there now and how long each remembers. From a start of `board serve` until the first list of who shares places with agents has come, the Agents view does not load and `/mcp` answers 503, though a send-away from a view already open takes effect; once a held list is no longer valid, a call asks to try again and the agents that sit leave. A view reads again when the page becomes visible, and the Agents view also follows by itself while it is visible. A read that fails shows its words in the view's place; on the Agents view, unless your session has ended, Board tries again by itself and they go. Both have an account menu at the foot of the left edge with your name, the theme and "Log out". Board deletes sessions past their end every 15 minutes. A start Board refuses ends with one line per refused setting that names the setting and never a value. The sessions last 12 hours, idle and absolute; the client address comes from the trusted proxies only, and the sign-in budget is kept per process, so Board runs as one replica until a shared budget replaces it.

## Configuration

Settings come from the environment, and a secret only as a file whose absolute path a setting names.

| Setting | Meaning |
|---|---|
| `BOARD_HOST` | Optional. The IP address or host name `board serve` listens on, `127.0.0.1` without it; the pod sets `0.0.0.0` so that its probes reach it, and a local run needs nothing. |
| `BOARD_DATABASE_URL` | The Postgres, as `postgresql://<user>@<host>:<port>/<database>`; it carries no password and no query parameter. |
| `BOARD_DATABASE_PASSWORD_FILE` | The absolute path of the file that holds the database user's password. |
| `BOARD_REDIS_URL` | The Redis that holds the front's listens and its wake channel, as `redis://<host>:<port>/<database>` or `rediss://`; the host is required, the port and the database number are optional, and it carries no user, no password, no query and no fragment. `board serve` refuses a start where the Redis does not confirm the front's subscription. |
| `BOARD_SHARING_LIST_URL` | The list of who shares places with agents, which platform's people-sharing serves, as `http://<host>:<port>/<path>`, with no user, query or fragment; https is refused, since no setting names a certificate authority. A list that does not answer stops no start and changes neither health path. |
| `BOARD_S3_BUCKET` | The bucket that keeps people's files, addressed by path. A bucket that is down stops no start and does not change `/health`; only the people routes notice it. |
| `AWS_ENDPOINT_URL_S3` | The S3 endpoint, as `http://<host>:<port>` or over `https`, with no path and no IPv6 zone. |
| `AWS_DEFAULT_REGION` | The endpoint's region. |
| `AWS_SHARED_CREDENTIALS_FILE` | The absolute path of the file that holds the bucket's key as its `[default]` entry. boto3 reads this and the two `AWS_*` names above itself. |
| `BOARD_OIDC_ISSUER` | The realm's issuer, an https URL; `board serve` reads its discovery document once at start. |
| `BOARD_PUBLIC_ORIGIN` | Where people reach Board, as `https://<host>` with no path; the issuer sends them back to it. `http://127.0.0.1:<port>` also holds, for a local run, which serves `/mcp` too; `make run` serves at `http://127.0.0.1:8000`, so the origin is that address. |
| `BOARD_TRUSTED_PROXIES` | The addresses and CIDR blocks of the proxies whose forwarding headers name the client, comma-separated. |
| `BOARD_SESSION_SECRET_FILE` | The absolute path of the file that holds the secret that signs the session cookie, at least 32 characters. |
| `BOARD_OIDC_CLIENT_SECRET_FILE` | The absolute path of the file that holds the client's secret at the issuer. |
| `REALM_CLIENT_ID` | The client Board signs people in as. |
| `REALM_LOGIN_GROUP` | The realm group whose members sign in, as a path such as `/apps/board`. |
| `REALM_ADMIN_GROUP` | The group of those who administer, a path below the login group. |
| `REALM_MCP_GROUP` | The group whose members' tokens `/mcp` admits, as a path. |
| `REALM_MCP_SCOPE` | The one scope a token needs at `/mcp`, which the challenge asks for. |
| `REALM_AGENT_GROUP` | The group of agent accounts, whose tokens `/mcp` admits and whose account Board creates at the first admission. |
| `REALM_MCP_CLIENT_ID` | The client whose tokens, besides an agent's own, `/mcp` admits. |
| `REALM_PEOPLE_CLIENT_ID` | Optional. The client whose access token from an admin reaches platform's people routes, which export and erase one person (see [`docs/person-data.md`](docs/person-data.md)); unset or empty, neither route exists. With it set, `REALM_LOGIN_GROUP` must be an `/apps/<name>` path, whose `<name>` the routes answer as the app. |

`board serve` reads the seven `REALM_` names the platform gives every app of the realm, the optional `REALM_PEOPLE_CLIENT_ID` and no other `REALM_` name; `board migrate` reads only the two database settings.

`board-messenger` reads its own five settings, all required, and none of the others:

| Setting | Meaning |
|---|---|
| `BOARD_MESSENGER_ORIGIN` | Where Board is reached, as `https://<host>` with no path; the messenger calls its `/mcp`. |
| `BOARD_MESSENGER_TOKEN_ENDPOINT` | The realm's token endpoint. |
| `BOARD_MESSENGER_CLIENT_ID` | The agent account's client in the realm, whose token must name an owner. |
| `BOARD_MESSENGER_SCOPE` | The scope it asks the token for, the server's `REALM_MCP_SCOPE`. |
| `BOARD_MESSENGER_CLIENT_SECRET_FILE` | The absolute path of the file that holds the client's secret, read at each mint. |

## Read on

- [`docs/VISION.md`](docs/VISION.md): what Board is for.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): the parts and how a request is answered.
- [`AGENTS.md`](AGENTS.md): the commands and rules for an agent that changes Board.
- `make -n <target>` prints a command; the targets are the `.PHONY` line of the `Makefile`.

## Release

A release is the `Release` workflow, dispatched on `main` once its review and CI are green:

```sh
gh workflow run release.yml -R overnightworks/board -f version=YYYY.MM.DD.N
```

It gates `main`, builds and attests the image `ghcr.io/overnightworks/board` and tags `vYYYY.MM.DD.N`. The image runs `board serve` as a non-root user on port 8080 and logs the release as `SERVICE_VERSION`. CI builds the same image without pushing it, runs `board migrate` from it on a read-only root and checks that `board serve` without the sign-in settings ends naming them.

To go back, set the older image. A release from before the release floor runs only on the schema it shipped with. A later one starts on a schema that only expanded since; where it may not, it refuses in a line that names a schema revision, and the oldest release that may run is the first tag whose `src/board/store/migrations/versions` holds that revision.

## Languages

Words live in one catalog per language under `frontend/src/lib/catalogs/`; German is the source and English is whole beside it. A further language is a new catalog file.

## License

MIT, see [`LICENSE`](LICENSE).
