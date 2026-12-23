# Contributing

Bug reports, ideas and pull requests are welcome. For a larger change, please open an issue first, so we can agree on the approach before you write the code.

## Setup

You need [uv](https://docs.astral.sh/uv/) and Python 3.12 or later. Docker is not needed for development.

```bash
git clone https://github.com/FrancescoUmberto/Geosync.git
cd Geosync
uv sync
```

## Checks

```bash
make test                    # uv run pytest
make test ARGS="-k bbox"     # only some tests
make test-log ARGS="-k bbox" # with logs
make check-all               # format, lint (ruff), type check (mypy --strict), test
make docs                    # build the documentation; warnings are errors
```

CI runs the same checks, without the automatic fixes, on every push and pull request.

## Guidelines

- Keep the code small and simple: less is better.
- Add a test for every change in behaviour. Tests must not use the network or Docker: use the fakes in `tests/`.
- Public functions and classes have docstrings and type hints; `mypy --strict` must pass.
- Update the documentation in `docs/` and the README when the behaviour or the configuration changes, and add a line to `CHANGELOG.md` under "Unreleased".
- Never commit OpenStreetMap data files (`.osm.pbf`, `.osm.bz2`, ...): OSM data is under the ODbL, not under this project's license.

By contributing, you agree that your contribution is released under the [Apache License 2.0](LICENSE).
