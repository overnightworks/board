# Board

Board is the hosted centre for decisions, roles and sessions that aco serves. It is the one place where its operator sees what the agents ask, answers, and sees which role works where. Today it serves a single page that says so, in German and English; the centre itself is built on this skeleton.

## Quick start

You need Python 3.14, [uv](https://docs.astral.sh/uv/), Node and [pnpm](https://pnpm.io/).

```sh
make install   # the Python dependencies
make run       # builds the page, then serves it at http://127.0.0.1:8000
```

`board --host <address> --port <port>` serves the built page where you ask; it refuses to start without the page build that `make frontend` writes. The page speaks the language your browser asks for, German when it asks for none Board offers.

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

It gates `main`, builds and attests the image `ghcr.io/overnightworks/board` and tags `vYYYY.MM.DD.N`. The image runs `board` as a non-root user on port 8080 and logs the release as `SERVICE_VERSION`. CI builds the same image without pushing it.

## Languages

Words live in one catalog per language under `frontend/src/lib/catalogs/`; German is the source and English is whole beside it. A further language is a new catalog file.

## License

MIT, see [`LICENSE`](LICENSE).
