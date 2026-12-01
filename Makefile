.PHONY: install lint words words-sync words-check format test test-stores dead e2e frontend frontend-check check run

install:
	uv sync --group dev

lint:
	uv run ruff check .
	uv run ruff format --check src tests
	uv run pyright
	PYTHONPATH=src uv run lint-imports
	$(MAKE) words-check

words:
	uv run design-catalogs

words-sync:
	uv run design-catalogs --sync

words-check:
	uv run design-catalogs --check

format:
	uv run ruff check --fix .
	uv run ruff format src tests

test:
	uv run pytest -n auto -m "not e2e and not integration"

test-stores:
	probe-run scripts/test_stores.sh uv run pytest -n 4 -m integration --no-cov

e2e: frontend
	probe-run scripts/test_stores.sh uv run pytest -m e2e -n 2 --no-cov

dead:
	uv run vulture src/board

frontend:
	cd frontend && pnpm install --frozen-lockfile && pnpm build

frontend-check:
	cd frontend && pnpm check && pnpm lint && pnpm test:coverage

check: lint test dead frontend-check

run: frontend
	uv run board migrate
	uv run board serve --host 127.0.0.1 --port 8000
