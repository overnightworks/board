# Board

Board is the hosted centre for decisions, roles and sessions that aco serves. It is the one place where its operator sees what the agents ask, answers, and sees which role works where. Today it serves a single page that says so, in German and English, and keeps a Postgres for the accounts and sessions that sign-in will use; the centre itself is built on this skeleton.

## Quick start

You need Python 3.14, [uv](https://docs.astral.sh/uv/), Node and [pnpm](https://pnpm.io/), and a Postgres whose URL and password file the settings below name.

```sh
make install   # the Python dependencies
make run       # builds the page, migrates the database, then serves it at http://127.0.0.1:8000
```

Board has two commands:

- `board migrate` brings the database to the schema of this image, and changes nothing on a database that is there; runs at once wait for one another. It reads only the database settings.
- `board serve` serves the built home page, the signed-out page at `GET /login`, the no-access page at `GET /no-access`, `GET /health` and `GET /health/live` on every interface at port 8080; `--host` and `--port` say otherwise. It refuses to start on a database that is not at the image's schema or does not answer, and without the page build that `make frontend` writes. `/health` is the readiness path: it answers 200 while the database answers and 503 while it does not. `/health/live` is the liveness path: it answers 200 while the process serves requests and checks nothing else, so a database outage does not restart the pod. Neither path redirects, with or without a trailing slash.

The pages speak the language your browser asks for, German when it asks for none Board offers. A start Board refuses ends with one line per refused setting that names the setting and never a value.

## Configuration

Settings come from the environment, and a secret only as a file whose absolute path a setting names.

| Setting | Meaning |
|---|---|
| `BOARD_DATABASE_URL` | The Postgres, as `postgresql://<user>@<host>:<port>/<database>`; it carries no password and no query parameter. |
| `BOARD_DATABASE_PASSWORD_FILE` | The absolute path of the file that holds the database user's password. |

## Read on

- [`docs/VISION.md`](docs/VISION.md): what Board is for; a draft until the operator blesses it.
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md): the parts and how a request is answered.
- [`AGENTS.md`](AGENTS.md): the commands and rules for an agent that changes Board.
- `make -n <target>` prints a command; the targets are the `.PHONY` line of the `Makefile`.

## Release

A release is the `Release` workflow, dispatched on `main` once its review and CI are green:

```sh
gh workflow run release.yml -R overnightworks/board -f version=YYYY.MM.DD.N
```

It gates `main`, builds and attests the image `ghcr.io/overnightworks/board` and tags `vYYYY.MM.DD.N`. The image runs `board serve` as a non-root user on port 8080 and logs the release as `SERVICE_VERSION`. CI builds the same image without pushing it, and runs `board migrate` and `board serve` from it on a read-only root.

## Languages

Words live in one catalog per language under `frontend/src/lib/catalogs/`; German is the source and English is whole beside it. A further language is a new catalog file.

## License

MIT, see [`LICENSE`](LICENSE).
