.PHONY: run test test-log lint format typecheck check-all docs release

LOG_LEVEL ?= DEBUG
BUMP ?= patch
ARGS ?=
CONFIG ?= configs/italy.yaml

run:        ## Run the project CLI
	uv run geosync check --config $(CONFIG)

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

docs:       ## Build the documentation into docs/_build/html (warnings are errors)
	uv run --group docs sphinx-build -W --keep-going -b html docs docs/_build/html

release: test  ## Bump the version (BUMP=patch|minor|major), commit, tag and push: CI publishes to PyPI
	@test -z "$$(git status --porcelain -- . ':!CHANGELOG.md')" || (echo "Commit your changes first: only CHANGELOG.md may be pending" && exit 1)
	uv version --bump $(BUMP)
	perl -pi -e "s/^version: .*/version: $$(uv version --short)/" CITATION.cff
	git commit -m "Release v$$(uv version --short)" pyproject.toml uv.lock CITATION.cff CHANGELOG.md
	git tag v$$(uv version --short)
	git push origin HEAD v$$(uv version --short)
