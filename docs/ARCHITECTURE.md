# Architecture

Audience: a developer or reviewer who needs the parts of Board, how a request is answered and where the boundaries lie.

## Context and Scope

Board is one process, started by `board serve`, that signs a member of its realm's login group in through the realm's issuer, stops everyone else, and serves the home page, the signed-out and no-access pages, the account's address and its readiness path over a Postgres it keeps. Its only listener is the HTTP server the command starts; its outgoing connections are the database and the issuer, which it reads once at start (discovery) and calls on each sign-in (code exchange, key set). A browser asks for a page and gets it in the language its `Accept-Language` header prefers, among the languages the catalogs hold.

```mermaid
flowchart LR
    browser[Browser] -->|GET /, /login or /no-access with Accept-Language| host[board.host]
    host -->|page and language| web[board.web]
    web -->|build, language, answer| webauth[webauth page shell and resolver]
    host -->|session gate, sign-in routes| auth[webauth sign-in]
    auth -->|authorization, code exchange, key set| issuer[Realm issuer]
    host -->|schema check, readiness, sign-in transactions| store[board.store]
    store -->|SQL| postgres[(Postgres)]
    webauth -->|page with html lang set, then assets| browser
    browser -->|loads its words| words[Generated word modules]
    catalogs[Catalogs, one .po per language] -.->|design-catalogs generates| words
    catalogs -.->|design-catalogs generates| web
```

## Building Block View

| Part | Job |
|---|---|
| `board.host` | The composition root and the `board` commands: `migrate` brings the database to head, and `serve` builds the app from the loaded page build, the database check and the sign-in (`host/sign_in.py`, the one composer of webauth's settings, gate and routes) and starts the server. |
| `board.web` | Loads the page build into webauth's page shell, which answers the home page, `/login` and `/no-access` and serves the assets; picks the page language with webauth's resolver, answers `/health` from the readiness check it is handed and `/health/live` from nothing, answers `/api/account` with the signed-in account's username and role, and holds the generated words module. |
| `board.store` | The Postgres: the engine, the Alembic migrations, `migrate` under an advisory lock, the check that the database is at the image's head, the readiness query, the tables (`accounts`, and webauth's `sessions`), the accounts store and the two transactions webauth asks of a host (the sign-in entry under an advisory lock, and the session read). |
| `board.config` | The settings (the database's, the sign-in's and the realm's names) and the secret-file reader; a refusal names the setting and never a value. |
| `frontend/` | The pages: a SvelteKit app on the design kit, built static into `src/board/web/build/`. The home page reads `<html lang>` once and loads that language's words; each sign-in page is prerendered without a script, once per language, from the kit's `SignInPage`. |
| Catalogs | `frontend/src/lib/catalogs/<tag>.po`: German is the source and every further language is whole. `design-catalogs` generates the typed modules for the page and for `board.web`. |

`host` sits above `web` and `store`, which do not import each other, and `config` is the floor they read; an exhaustive import contract holds the direction. Logging goes through logline: one JSON line per request.

## Deployment View

Board runs from the image the `Release` workflow pushes to `ghcr.io/overnightworks/board` and attests. The `Dockerfile` builds the page in a Node stage and installs the locked dependencies and the wheel in Python stages, so the final image carries neither Node nor git. It runs `board serve` as the numeric user 1001, listening on all interfaces at port 8080, with the release in `SERVICE_VERSION`. The platform runs `board migrate` as an init container before it, and probes `/health` for readiness and `/health/live` for liveness. CI's `Image` job builds the same image without pushing it and runs both commands from it on a read-only root against a throwaway Postgres.

## Runtime View

The init order is `board migrate`, then `board serve`. `migrate` takes a Postgres advisory lock, so runs at once wait for one another, and applies the migrations, and refuses a database a newer image migrated; the image carries them and `0001` is never edited once a release has applied it. `serve` refuses to start on a database that is not at the image's head, which includes one a newer image migrated, and on one that does not answer or refuses the login; each refusal is one stderr line that names `board migrate`, the newer image that migrated the database, or `BOARD_DATABASE_URL` and `BOARD_DATABASE_PASSWORD_FILE`. It then reads the issuer's discovery document and the two secret files once; an issuer whose document cannot be read, or a secret file that is missing, empty or unreadable, is a line that names `BOARD_OIDC_ISSUER`, `BOARD_SESSION_SECRET_FILE` or `BOARD_OIDC_CLIENT_SECRET_FILE`, as is every malformed or missing sign-in setting. The pod holds at most ten connections: nine in the requests' engine and one in the readiness check, whose probes that arrive during a check share its answer so that the public `/health` cannot take more. The requests' engine hides statement parameters and sets no `echo`, so `sqlalchemy.engine` stays silent and no password or parameter reaches a log.

The server reads the build once at start and refuses to start on a build webauth's page shell refuses, which includes a missing one and a sign-in page that holds a script. Each request for `/` is answered with the built shell, and each request for `/login` and `/no-access` with that page, in the resolved language: `<html lang>` carries it, with `Content-Language`, `Vary: Accept-Language, Cookie`, `Cache-Control: no-cache` and a strong `ETag`. assets are served from the build's `_app` directory, and `/health` answers 200 while a query on a connection the readiness check opens for itself succeeds and 503 while it does not (a stalled database ends in 503 at the check's deadline, connect and query together, when the check closes its connection and the next probe opens a fresh one; the check runs on the event loop and holds no worker thread), and never redirects; `/health/live` answers 200 while the process serves requests and reads neither the database nor the readiness check, so a database outage takes the pod out of service without restarting it, and it never redirects either; every other address answers 404 once signed in. Without a session a navigation is sent to `/auth/start` with `next` naming the page, and an API call gets 401: the gate lets through only the health paths, the sign-in routes webauth derives and the sign-in pages with the files they name. `/auth/start` sends the browser to the issuer; `/auth/callback` exchanges the code, checks that the person is in `REALM_LOGIN_GROUP` and stores a session, or sends a person who is not to `/no-access` with no session stored; a refused callback shows the login-failed page with 403. `POST /logout` shows webauth's logout page, which posts to the issuer's end-session endpoint (a button is the fallback without script), and the issuer sends the browser to `/login`; the issuer's back-channel logout token ends the session at `/auth/backchannel-logout`. A person signed in as a member of `REALM_ADMIN_GROUP` holds the role `admin`. The home page then loads the words of the language in `<html lang>` and draws its heading and sentence; a sign-in page is complete as served.

## Crosscutting Concepts

- **Languages:** the catalogs are the only source of text; no page holds a literal and no switch exists. The browser's language decides, for the pages, the issuer's `ui_locales` and the logout page, until a signed-in account brings its own.
- **Trust:** the sign-in pages, `/health` and `/health/live` are public; they are static and carry no person's data, and every other address needs a session. webauth decides who is admitted and keeps the cookie (12 hours idle and absolute, `Secure`, `SameSite=Lax`, bound to the public origin's host); the content security policy admits the page's own inline script and style by hash and never `'unsafe-inline'`. The database URL names no password and the secrets are read from files; a missing, empty or unreadable file stops the start, and no log line carries a token, a cookie, a username or an email (`sub` may stand). The issuer's back-channel call reaches `/auth/backchannel-logout` over the internal network only, and the trusted-proxy range is the platform's: its NetworkPolicy admits only the proxy. The sign-in budget is kept per process, so with more than one replica a client's budget multiplies by their number; the platform runs one replica until a shared budget replaces it.
- **Stores:** `accounts` and `sessions` are read and written only by webauth through Board's transactions; Board's own code reads the account of the request through webauth's `current_user`, for `/api/account`.
- **Proof:** unit tests cover the settings, the refusals and the routes; the integration tests (marked `integration`) run against a throwaway Postgres and cover the migration, the head check and the readiness query; webauth's store contract runs over Board's adapter; the end-to-end pass drives Chromium over a migrated database and the built page in every language, against the app composed as `board serve` composes it and a fake issuer in place of the realm (the sign-in flows, the no-access page and the log-out); branch coverage is judged over all three together.
