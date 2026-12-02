# Architecture

Audience: a developer or reviewer who needs the parts of Board, how a request is answered and where the boundaries lie.

## Context and Scope

Board is one process, started by `board serve`, that serves the home page, the signed-out and no-access pages and its readiness path over a Postgres it keeps. Nothing signs a person in yet; its only listener is the HTTP server the command starts, and its only outgoing connection is the one to the database. A browser asks for a page and gets it in the language its `Accept-Language` header prefers, among the languages the catalogs hold.

```mermaid
flowchart LR
    browser[Browser] -->|GET /, /login or /no-access with Accept-Language| host[board.host]
    host -->|page and language| web[board.web]
    web -->|build, language, answer| webauth[webauth page shell and resolver]
    host -->|schema check, readiness| store[board.store]
    store -->|SQL| postgres[(Postgres)]
    webauth -->|page with html lang set, then assets| browser
    browser -->|loads its words| words[Generated word modules]
    catalogs[Catalogs, one .po per language] -.->|design-catalogs generates| words
    catalogs -.->|design-catalogs generates| web
```

## Building Block View

| Part | Job |
|---|---|
| `board.host` | The composition root and the `board` commands: `migrate` brings the database to head, and `serve` builds the app from the loaded page build and the database check and starts the server. |
| `board.web` | Loads the page build into webauth's page shell, which answers the home page, `/login` and `/no-access` and serves the assets; picks the page language with webauth's resolver, answers `/health` from the readiness check it is handed and `/health/live` from nothing, and holds the generated words module. |
| `board.store` | The Postgres: the engine, the Alembic migrations, `migrate` under an advisory lock, the check that the database is at the image's head, the readiness query, and the tables (`accounts`, and webauth's `sessions`). |
| `board.config` | The settings and the secret-file reader; a refusal names the setting and never a value. |
| `frontend/` | The pages: a SvelteKit app on the design kit, built static into `src/board/web/build/`. The home page reads `<html lang>` once and loads that language's words; each sign-in page is prerendered without a script, once per language, from the kit's `SignInPage`. |
| Catalogs | `frontend/src/lib/catalogs/<tag>.po`: German is the source and every further language is whole. `design-catalogs` generates the typed modules for the page and for `board.web`. |

`host` sits above `web` and `store`, which do not import each other, and `config` is the floor they read; an exhaustive import contract holds the direction. Logging goes through logline: one JSON line per request.

## Deployment View

Board runs from the image the `Release` workflow pushes to `ghcr.io/overnightworks/board` and attests. The `Dockerfile` builds the page in a Node stage and installs the locked dependencies and the wheel in Python stages, so the final image carries neither Node nor git. It runs `board serve` as the numeric user 1001, listening on all interfaces at port 8080, with the release in `SERVICE_VERSION`. The platform runs `board migrate` as an init container before it, and probes `/health` for readiness and `/health/live` for liveness. CI's `Image` job builds the same image without pushing it and runs both commands from it on a read-only root against a throwaway Postgres.

## Runtime View

The init order is `board migrate`, then `board serve`. `migrate` takes a Postgres advisory lock, so runs at once wait for one another, and applies the migrations, and refuses a database a newer image migrated; the image carries them and `0001` is never edited once a release has applied it. `serve` refuses to start on a database that is not at the image's head, which includes one a newer image migrated, and on one that does not answer or refuses the login; each refusal is one stderr line that names `board migrate`, the newer image that migrated the database, or `BOARD_DATABASE_URL` and `BOARD_DATABASE_PASSWORD_FILE`. The pod holds at most ten connections: nine in the requests' engine and one in the readiness check, whose probes that arrive during a check share its answer so that the public `/health` cannot take more. The requests' engine hides statement parameters and sets no `echo`, so `sqlalchemy.engine` stays silent and no password or parameter reaches a log.

The server reads the build once at start and refuses to start on a build webauth's page shell refuses, which includes a missing one and a sign-in page that holds a script. Each request for `/` is answered with the built shell, and each request for `/login` and `/no-access` with that page, in the resolved language: `<html lang>` carries it, with `Content-Language`, `Vary: Accept-Language, Cookie`, `Cache-Control: no-cache` and a strong `ETag`. The login-failed page is built and loaded and answers at no address; assets are served from the build's `_app` directory, and `/health` answers 200 while a query on a connection the readiness check opens for itself succeeds and 503 while it does not (a stalled database ends in 503 at the check's deadline, connect and query together, when the check closes its connection and the next probe opens a fresh one; the check runs on the event loop and holds no worker thread), and never redirects; `/health/live` answers 200 while the process serves requests and reads neither the database nor the readiness check, so a database outage takes the pod out of service without restarting it, and it never redirects either; every other address answers 404. The home page then loads the words of the language in `<html lang>` and draws its heading and sentence; a sign-in page is complete as served.

## Crosscutting Concepts

- **Languages:** the catalogs are the only source of text; no page holds a literal and no switch exists. The browser's language decides until a signed-in account brings its own.
- **Trust:** the pages, `/health` and `/health/live` are public; the pages are static and carry no person's data. The database URL names no password; the password is read from a file, and a missing or empty file stops the start.
- **Stores without a reader:** `accounts` and `sessions` have no reader until sign-in lands.
- **Proof:** unit tests cover the settings, the refusals and the routes; the integration tests (marked `integration`) run against a throwaway Postgres and cover the migration, the head check and the readiness query; the end-to-end render pass drives the real commands over a migrated database and the built page in every language; branch coverage is judged over all three together.
