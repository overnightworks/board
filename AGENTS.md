# board

## Commands

`make -n <target>` prints a target; the targets are the `.PHONY` line of the `Makefile`.

- `make install`: the Python dependencies; run it once.
- `make lint`: ruff, the import contract and the catalog check. `make types`: pyright. Both are the static checks to run locally.
- `uv run pytest -n 4 <test paths or -k selection>`: the named tests that need no store, with `PYTHONPATH=src`; the full suite runs in CI.
- `scripts/test_stores.sh uv run pytest -n 4 <test paths>`: the integration tests (marked `integration`) against a throwaway Postgres, Redis and Garage the script starts and removes; `make test-stores` runs them all. CI runs the same tests against a Postgres and a Redis service and platform's Garage.
- `make frontend`: installs the frontend and builds the page into `src/board/web/build/`; the server refuses to start without it.
- `scripts/test_stores.sh probe-run uv run pytest tests/e2e`: the render pass in Chromium over a migrated database; run `make frontend` first and install Playwright's Chromium once. It runs in CI.
- `cd frontend && pnpm check && pnpm lint`: svelte-check and the frontend linter; `pnpm exec vitest run <file>...` runs named Vitest files.
- `make wire`: regenerates `frontend/src/lib/api/` (the OpenAPI document and `paths.ts` from the server, then `types.ts`); `make wire && git diff --exit-code -- frontend/src/lib/api` checks it, and CI runs the halves in its Lint and test and Frontend jobs (`make wire-document` is the server half).
- `make words`: regenerates `frontend/src/lib/words/` and `src/board/web/words.py` from the catalogs; `make words-sync` first brings every further catalog in line with `de.po` by key.
- `quality check`: runs the gate's rules locally; `quality check --fix` lowers or records the entries in `quality/baseline.toml`.
- `make run`: builds the page, migrates the database the settings name, then serves it.

## Rules

- Never edit `frontend/src/lib/api/` by hand; change the route or its answer model and run `make wire`.
- Never edit `frontend/src/lib/words/` or `src/board/web/words.py` by hand; `de.po` is the source catalog, so change it and regenerate. Every text a page shows is a catalog key; no literal text and no language switch.
- A new Python package is placed in a layer of the import-linter contract in `pyproject.toml`, which is exhaustive: `host` composes `web` and `store`, which do not import each other; `messenger` stands beside `host` and imports only `config` and `tool_contract`; all above `config`.
- Migration `0001` is never edited once a release has applied it; a change to its columns is a new migration.
- Fleet libraries (aco, agents, webauth, logline, tandem, design) are pinned by release tag in `[tool.uv.sources]` and locked by `uv lock`, the kit's npm package by release tarball; Dependabot moves the fleet pins in one group.
- A release is `gh workflow run release.yml -R overnightworks/board -f version=YYYY.MM.DD.N`, dispatched only once `main`'s review and CI are green; `gh attestation verify` checks the image it publishes.
- `quality/config.toml` holds the gate's settings, and `quality/baseline.toml` is written only by `quality check --fix`.

## Owners

- overnightworks/quality owns the gate (`quality / verdict`) and the CodeQL caller.
- overnightworks/design owns the kit and the catalog generator; overnightworks/webauth owns the language resolver.
- overnightworks/platform owns the repository's settings.
- aco's head decides for Board until a Board head starts.

## Documents

- `README.md`: read to install Board, serve the page and release it.
- `docs/VISION.md`: read when judging whether a change fits what Board is for.
- `docs/ARCHITECTURE.md`: read when a change moves a part, a boundary or a dependency direction.
- `docs/person-data.md`: read when a change adds data about a person, since the people routes must export and erase it.
