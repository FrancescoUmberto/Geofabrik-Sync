"""
Command line interface: ``geofabrik-sync check|update --config FILE``.

Results go to stdout, logs to stderr. Exit codes: 0 if every extract succeeded, 1 if
at least one failed, 2 if the arguments or the configuration are invalid.
"""

import argparse
from pathlib import Path

from .config import Config, ConfigError
from .log import configure_logging
from .sync import Result, check, update

COMMANDS = {"check": check, "update": update}


def main() -> int:
    parser = argparse.ArgumentParser(description="Keep Geofabrik extracts up to date.")
    parser.add_argument(
        "command",
        choices=COMMANDS,
        help="check: tell what update would do; update: bring the files up to date",
    )
    parser.add_argument("--config", type=Path, required=True, help="YAML file")
    args = parser.parse_args()

    configure_logging()
    try:
        config = Config.load_config(args.config)
    except (ConfigError, OSError) as e:
        parser.error(str(e))

    results = COMMANDS[args.command](config)
    for result in results:
        print(_describe(result))
    return 1 if any(result.error for result in results) else 0


def _describe(result: Result) -> str:
    if result.action is None:
        return f"{result.extract}: failed ({result.error})"
    position = result.position.sequence if result.position else "none"
    return f"{result.extract}: {result.action.value} (local sequence: {position})"
