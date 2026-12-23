"""
Command line interface: ``geosync check|update|restore --config FILE``.

Results go to stdout, logs to stderr. Exit codes: 0 on success, 1 if at least one
extract failed, 2 if the arguments or the configuration are invalid.
"""

import argparse
from datetime import date
from pathlib import Path

from .config import Config, ConfigError
from .history import HistoryError, restore
from .log import configure_logging
from .sync import Result, check, update

COMMANDS = {"check": check, "update": update}


def main() -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, required=True, help="YAML file")
    parser = argparse.ArgumentParser(description="Keep Geofabrik extracts up to date.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", parents=[common], help="tell what update would do")
    commands.add_parser("update", parents=[common], help="bring the files up to date")
    rec = commands.add_parser(
        "restore",
        parents=[common],
        help="rebuild a past version from the history",
    )
    rec.add_argument(
        "--extract",
        help="e.g. europe/italy/sud; optional if the configuration has only one",
    )
    at = rec.add_mutually_exclusive_group(required=True)
    at.add_argument("--sequence", type=int, help="a diff sequence number")
    at.add_argument(
        "--date",
        type=date.fromisoformat,
        help="YYYY-MM-DD: the last version published that day",
    )
    args = parser.parse_args()

    configure_logging()
    try:
        config = Config.load_config(args.config)
    except (ConfigError, OSError) as e:
        parser.error(str(e))

    if args.command == "restore":
        extract = args.extract
        if extract is None:
            if len(config.extracts) != 1:
                rec.error(f"--extract is required: {', '.join(config.extracts)}")
            [extract] = config.extracts
        try:
            path = restore(
                config,
                extract,
                args.sequence if args.sequence is not None else args.date,
            )
        except (HistoryError, OSError, RuntimeError) as e:
            print(f"{extract}: failed ({e})")
            return 1
        print(f"{extract}: restored to {path}")
        return 0

    results = COMMANDS[args.command](config)
    for result in results:
        print(_describe(result))
    return 1 if any(result.error for result in results) else 0


def _describe(result: Result) -> str:
    if result.action is None:
        return f"{result.extract}: failed ({result.error})"
    position = result.position.sequence if result.position else "none"
    return f"{result.extract}: {result.action.value} (local sequence: {position})"
