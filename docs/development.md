# Development

The project uses [uv](https://docs.astral.sh/uv/) and Python 3.12.

```bash
make test        # uv run pytest
make check-all   # format, lint (ruff), type check (mypy --strict), test
make docs        # build this documentation into docs/_build/html
```

Tests need no network and no Docker: downloads and Docker are replaced by fakes, and diffs are served by a local HTTP server. The CI runs the same checks, without auto-fixes, and builds the documentation.

Never commit OpenStreetMap data: the repository's licence depends on keeping it out.
