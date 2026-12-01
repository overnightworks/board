# Architecture

Audience: a developer or reviewer who needs the parts of Board, how a request is answered and where the boundaries lie.

## Context and Scope

Board is one process, started by the `board` command, that serves one page. The page carries no sign-in and Board has no store; its only listener is the local HTTP server the command starts. A browser asks for the page and gets it in the language its `Accept-Language` header prefers, among the languages the catalogs hold.

```mermaid
flowchart LR
    browser[Browser] -->|GET / with Accept-Language| host[board.host]
    host -->|page and language| web[board.web]
    web -->|resolve language| webauth[webauth resolver]
    web -->|shell with html lang set, then assets| browser
    browser -->|loads its words| words[Generated word modules]
    catalogs[Catalogs, one .po per language] -.->|design-catalogs generates| words
    catalogs -.->|design-catalogs generates| web
```

## Building Block View

| Part | Job |
|---|---|
| `board.host` | The composition root and the `board` command: builds the app from the page build and starts the server. |
| `board.web` | Serves the built page and its assets, picks the page language with webauth's resolver, and holds the generated words module. |
| `frontend/` | The page: a SvelteKit app on the design kit, built static into `src/board/web/build/`. It reads `<html lang>` once and loads that language's words. |
| Catalogs | `frontend/src/lib/catalogs/<tag>.po`: German is the source and every further language is whole. `design-catalogs` generates the typed modules for the page and for `board.web`. |

`host` sits above `web`; an exhaustive import contract holds the direction. Logging goes through logline: one JSON line per request.

## Deployment View

Board runs from the image the `Release` workflow pushes to `ghcr.io/overnightworks/board` and attests. The `Dockerfile` builds the page in a Node stage and installs the locked dependencies and the wheel in Python stages, so the final image carries neither Node nor git. It runs `board` as the numeric user 1001, listening on all interfaces at port 8080, with the release in `SERVICE_VERSION`. CI's `Image` job builds the same image without pushing it.

## Runtime View

The server reads the build once at start and refuses to start without it. Each request for `/` is answered with the built shell whose `<html lang>` carries the resolved language, with `Content-Language` and `Vary: Accept-Language`; assets are served from the build's `_app` directory, and every other address answers 404. The page then loads the words of the language in `<html lang>` and draws its heading and sentence.

## Crosscutting Concepts

- **Languages:** the catalogs are the only source of text; no page holds a literal and no switch exists. The browser's language decides until a signed-in account brings its own.
- **Trust:** the page is public and static; it carries no person's data.
- **Proof:** unit tests cover the server; the end-to-end render pass drives the real command and the built page in every language; branch coverage is judged over both together.
