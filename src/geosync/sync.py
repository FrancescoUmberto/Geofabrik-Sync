"""Keep the local PBFs up to date: decide what each extract needs, then do it."""

from dataclasses import dataclass
from datetime import timedelta
from enum import Enum
from pathlib import Path

import requests

from .config import Config, OverpassConfig, RecoveryConfig, overpass_installed
from .geofabrik.downloader import download_pbf_file, fetch_remote_state
from .geofabrik.updater import update_pbf
from .history import rotate
from .log import Logger
from .state import Context, ReplicationState

log = Logger(__name__)

MAX_MISSING_DIFFS = 3  # if the next diff is missing, wait until this many are due


class Action(Enum):
    """What was done to an extract, or would be done by ``check``."""

    UP_TO_DATE = "up to date"
    APPLY_DIFFS = "apply diffs"
    FULL_DOWNLOAD = "full download"


@dataclass(frozen=True)
class Result:
    """Outcome for one extract: ``action`` and ``position``, or ``error``."""

    extract: str
    action: Action | None = None
    position: ReplicationState | None = None
    error: Exception | None = None


def check(config: Config) -> list[Result]:
    """Tell what ``update()`` would do, without changing anything."""
    return [_sync(extract, config, dry_run=True) for extract in config.extracts]


def update(config: Config) -> list[Result]:
    """
    Update every extract. One that fails does not stop the others. If Overpass is
    disabled, it is stopped, unless ``geosync serve`` started it.
    """
    results = [_sync(extract, config, dry_run=False) for extract in config.extracts]
    if not config.overpass.enabled and overpass_installed():
        from .overpass import overpass  # only with the overpass extra

        overpass.stop_overpass(keep_served=True)
    return results


def decide(
    local: ReplicationState | None, remote: ReplicationState, max_lag_days: int
) -> Action:
    if local is None:
        return Action.FULL_DOWNLOAD
    if local.sequence >= remote.sequence:
        return Action.UP_TO_DATE
    if remote.timestamp - local.timestamp > timedelta(days=max_lag_days):
        return Action.FULL_DOWNLOAD
    return Action.APPLY_DIFFS


def _sync(extract: str, config: Config, dry_run: bool) -> Result:
    try:
        bbox = config.overpass.bbox if config.converts_to_bz2(extract) else None
        ctx = Context(extract, config.data_dir, bbox)
        local = _local_state(ctx, config.recovery)
        remote = fetch_remote_state(ctx)
        action = decide(local, remote, config.recovery.max_lag_days)
        log.info("%s: %s", extract, action.value)

        if not dry_run:
            history = config.history
            # The base is the PBF before the diffs change it, so that they follow it.
            if history.enabled and local and action is not Action.FULL_DOWNLOAD:
                rotate(ctx, history.keep_days, full_download=False)
            if local and action is Action.APPLY_DIFFS:
                diffs_dir = ctx.diffs_dir if history.enabled else None
                action = _apply_diffs(ctx, local, remote, config.recovery, diffs_dir)
            if action is Action.FULL_DOWNLOAD:
                download_pbf_file(ctx)
                if history.enabled:  # a new file: it does not follow from diffs
                    rotate(ctx, history.keep_days, full_download=True)
            local = ctx.local_state()
        if config.converts_to_bz2(extract):
            _overpass(ctx, config.overpass, dry_run)
        return Result(extract, action, local)
    except Exception as e:
        log.error("%s: failed", extract, exc_info=True)
        return Result(extract, error=e)


def _overpass(ctx: Context, config: OverpassConfig, dry_run: bool) -> None:
    """Bring the BZ2, then the Overpass database, in step with the PBF."""
    from .overpass import overpass  # enabled, so the extra is installed

    if dry_run:
        if ctx.bz2.outdated(ctx.pbf):
            log.info("%s: would convert to BZ2 and rebuild Overpass", ctx.extract)
        elif overpass.needs_rebuild(ctx.bz2):
            log.info("%s: would rebuild Overpass", ctx.extract)
        return
    if ctx.bz2.outdated(ctx.pbf):
        ctx.bz2.convert_from(ctx.pbf)
    overpass.update_overpass(ctx.bz2, config)


def _local_state(ctx: Context, recovery: RecoveryConfig) -> ReplicationState | None:
    try:
        return ctx.local_state()
    except RuntimeError as e:
        if not recovery.full_download_on_corruption:
            raise
        log.warning("%s: unreadable PBF: %s", ctx.extract, e)
        return None


def _apply_diffs(
    ctx: Context,
    local: ReplicationState,
    remote: ReplicationState,
    recovery: RecoveryConfig,
    diffs_dir: Path | None,
) -> Action:
    """Apply the diffs, or return ``FULL_DOWNLOAD`` if they cannot be used."""
    try:
        update_pbf(ctx, local, remote, diffs_dir)
        return Action.APPLY_DIFFS
    except RuntimeError as e:
        if not recovery.full_download_on_corruption:
            raise
        log.warning("%s: unreadable PBF or diff: %s", ctx.extract, e)
    except requests.HTTPError as e:
        # Some diffs may have been applied before the missing one.
        position = ctx.local_state()
        if position and remote.sequence - position.sequence < MAX_MISSING_DIFFS:
            raise
        log.warning("%s: missing diff: %s", ctx.extract, e)
    return Action.FULL_DOWNLOAD
