.PHONY: run test test-log lint format typecheck check-all

LOG_LEVEL ?= DEBUG
ARGS ?=

run:        ## Run the project CLI
	uv run geofabrik-sync check

test:       ## Run tests
	uv run pytest $(ARGS)

test-log:   ## Run tests showing logs (LOG_LEVEL=DEBUG|INFO|..., ARGS="-k name")
	GEOSYNC_LOG_LEVEL=$(LOG_LEVEL) uv run pytest -o log_cli=true --log-cli-level=$(LOG_LEVEL) $(ARGS)

lint:       ## Lint with auto-fixes
	uv run ruff check . --fix

format:     ## Format code
	uv run ruff format .

typecheck:  ## Type-check
	uv run mypy src

check-all: format lint typecheck test  ## Run all quality checks
