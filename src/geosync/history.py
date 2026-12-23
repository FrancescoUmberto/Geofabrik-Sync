"""
Past versions of an extract: a base PBF, and the diffs applied after it.

Files, next to ``{zone}-latest.osm.pbf``:

- ``{zone}-base-{seq}.osm.pbf``: a base, the PBF at sequence ``seq``. It is a hard
  link to the latest PBF, so it costs no space until the next update replaces that.
- ``{zone}-diffs/``: the diffs applied since, as on the server (``000/004/063.osc.gz``).
- ``{zone}-rec-{seq}.osm.pbf``: a PBF rebuilt by ``restore()``; never deleted.

A base and the diffs after it form a chain. A full download, or a base older than
``keep_days``, starts a new chain; the chain before the previous one is then deleted,
so the last ``keep_days`` days stay restorable.
"""

import os
import shutil
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import Config
from .geofabrik.mirror import (
    MirroredReplicationServer,
    diff_path,
    local_states,
    remove_up_to,
)
from .geofabrik.updater import apply_diffs
from .log import Logger
from .shared import normalize_extract, updates_url
from .state import Context, ReplicationState

log = Logger(__name__)


class HistoryError(Exception):
    """Raised when a version cannot be restored from the files on disk."""


def rotate(ctx: Context, keep_days: int | None, full_download: bool) -> None:
    """
    Start a new chain from the latest PBF if needed, then delete the old chains.

    A new chain starts after a full download, when there is no base, or when the
    newest base is ``keep_days`` older than the latest PBF.
    """
    latest = ctx.pbf.replication_state()
    if latest is None:
        return
    bases = ctx.bases()
    if bases and not full_download:
        newest = ctx.base(bases[-1]).replication_state()
        fresh = keep_days is None or (
            newest is not None
            and latest.timestamp - newest.timestamp < timedelta(days=keep_days)
        )
        if fresh or bases[-1] == latest.sequence:
            return

    base = ctx.base(latest.sequence)
    if not base.exists():
        _link_or_copy(ctx.pbf.path, base.path)
        log.info("%s: new history base at sequence %d", ctx.extract, latest.sequence)
        bases = ctx.bases()
    if keep_days is not None and len(bases) > 2:
        for old in bases[:-2]:
            ctx.base(old).path.unlink()
        remove_up_to(ctx.diffs_dir, bases[-2])
        log.info("%s: deleted the history before %d", ctx.extract, bases[-2])


def restore(config: Config, extract: str, at: int | date) -> Path:
    """
    Rebuild the PBF of ``extract`` at a past version, from a base and its diffs.

    :param at: A sequence, or a day: the last version published by the end of it,
        in UTC.
    :return: The new ``{zone}-rec-{seq}.osm.pbf``.
    :raises HistoryError: if the files on disk do not reach that version.
    """
    if normalize_extract(extract) not in config.extracts:
        raise HistoryError(f"{extract} is not one of the configured extracts")
    ctx = Context(extract, config.data_dir)
    sequence = at if isinstance(at, int) else _sequence_at(ctx, at)
    base = max((b for b in ctx.bases() if b <= sequence), default=None)
    if base is None:
        raise HistoryError(f"no history base at or before {sequence}")
    missing = [
        s
        for s in range(base + 1, sequence + 1)
        if not diff_path(ctx.diffs_dir, s).exists()
    ]
    if missing:
        raise HistoryError(f"diff {missing[0]} is not on disk")

    source, target = ctx.base(base), ctx.restored(sequence)
    log.info("%s: restoring sequence %d from base %d", ctx.extract, sequence, base)
    if base == sequence:
        _copy(source.path, target.path)
        return target.path
    position = source.replication_state()
    if position is None:
        raise HistoryError(f"{source.path.name} has no replication position")
    url = updates_url(ctx.extract)
    with (
        MirroredReplicationServer(url, ctx.diffs_dir, offline=True) as server,
        TemporaryDirectory(dir=target.path.parent) as tmp,
    ):
        partial = Path(tmp) / target.path.name
        apply_diffs(server, source.path, partial, position, sequence)
        os.replace(partial, target.path)
    return target.path


def _sequence_at(ctx: Context, day: date) -> int:
    """The last version published by the end of ``day``, among the files on disk."""
    end = datetime.combine(day, time.max, UTC)
    states: list[ReplicationState] = list(local_states(ctx.diffs_dir).values())
    states += [s for b in ctx.bases() if (s := ctx.base(b).replication_state())]
    sequence = max((s.sequence for s in states if s.timestamp <= end), default=None)
    if sequence is None:
        raise HistoryError(f"no version on disk as old as {day}")
    return sequence


def _link_or_copy(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError:  # e.g. a file system without hard links
        _copy(source, target)


def _copy(source: Path, target: Path) -> None:
    """Copy so that ``target`` appears only when complete."""
    with TemporaryDirectory(dir=target.parent) as tmp:
        partial = Path(tmp) / target.name
        shutil.copyfile(source, partial)
        os.replace(partial, target)
