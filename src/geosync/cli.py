"""
Command line interface: ``geosync check|update|restore --config FILE``, and
``geosync extract|serve FILE`` and ``geosync stop``, which need no configuration.

Results go to stdout, logs to stderr. Exit codes: 0 on success, 1 if at least one
extract failed, 2 if the arguments or the configuration are invalid.
"""

import argparse
from datetime import date
from pathlib import Path

from .config import Config, ConfigError
from .extract import extract
from .history import HistoryError, restore
from .log import configure_logging
from .serve import serve, stop_overpass
from .state import BBox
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
    cut = commands.add_parser("extract", help="cut an area out of an OSM file")
    cut.add_argument("source", type=Path, help="e.g. data/sud-latest.osm.pbf")
    cut.add_argument(
        "--bbox",
        type=_bbox,
        required=True,
        help="min_lon,min_lat,max_lon,max_lat",
    )
    cut.add_argument(
        "--output",
        type=Path,
        help="its extension sets the format; default: {name}_{bbox}.osm.pbf",
    )
    srv = commands.add_parser("serve", help="serve an OSM file with Overpass")
    srv.add_argument("source", type=Path, help="e.g. data/sud-rec-4065.osm.pbf")
    srv.add_argument("--bbox", type=_bbox, help="serve only this area")
    srv.add_argument("--port", type=int, default=12345, help="default: 12345")
    commands.add_parser("stop", help="stop Overpass, whoever started it")
    args = parser.parse_args()

    configure_logging()
    if args.command == "serve":
        try:
            serve(args.source, args.bbox, args.port)
        except Exception as e:  # e.g. Docker not running: reported, not raised
            print(f"{args.source}: failed ({e})")
            return 1
        print(
            f"{args.source}: Overpass on http://localhost:{args.port}/api/interpreter"
        )
        return 0
    if args.command == "stop":
        try:
            stopped = stop_overpass()
        except RuntimeError as e:
            print(f"failed ({e})")
            return 1
        print("Overpass stopped" if stopped else "Overpass was not running")
        return 0
    if args.command == "extract":
        try:
            path = extract(args.source, args.bbox, args.output)
        except (OSError, RuntimeError) as e:
            print(f"{args.source}: failed ({e})")
            return 1
        print(f"{args.source}: extracted to {path}")
        return 0

    try:
        config = Config.load_config(args.config)
    except (ConfigError, OSError) as e:
        parser.error(str(e))

    if args.command == "restore":
        chosen = args.extract
        if chosen is None:
            if len(config.extracts) != 1:
                rec.error(f"--extract is required: {', '.join(config.extracts)}")
            [chosen] = config.extracts
        try:
            path = restore(
                config,
                chosen,
                args.sequence if args.sequence is not None else args.date,
            )
        except (HistoryError, OSError, RuntimeError) as e:
            print(f"{chosen}: failed ({e})")
            return 1
        print(f"{chosen}: restored to {path}")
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


def _bbox(text: str) -> BBox:
    """``--bbox min_lon,min_lat,max_lon,max_lat``."""
    try:
        values = [float(value) for value in text.split(",")]
        if len(values) != 4:
            raise ValueError(f"expected 4 numbers separated by commas, got {text!r}")
        return BBox(*values)
    except ValueError as e:
        raise argparse.ArgumentTypeError(str(e)) from e
