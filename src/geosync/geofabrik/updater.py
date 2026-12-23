import os
from pathlib import Path
from tempfile import TemporaryDirectory

from osmium.replication.server import ReplicationServer

from ..log import Logger
from ..shared import updates_url
from ..state import PBF, Context, ReplicationState
from .mirror import MirroredReplicationServer

log = Logger(__name__)

MAX_DIFF_SIZE = 512 * 1024  # kB of diffs held in memory; each round rewrites the PBF


class UpdateError(Exception):
    """Raised when the diffs cannot be applied now, but a retry may work."""


def update_pbf(
    ctx: Context,
    local: ReplicationState,
    remote: ReplicationState,
    diffs_dir: Path | None = None,
) -> ReplicationState:
    """
    Apply to the local PBF the diffs between ``local`` and ``remote``.

    Each round replaces the PBF only when the new one is complete.

    :param diffs_dir: Where to keep the diffs, for the history; None keeps none.
    :return: The new position of the PBF.
    :raises UpdateError: if the diffs cannot be downloaded.
    :raises requests.HTTPError: if the server does not have the next diff.
    :raises RuntimeError: if osmium cannot read the PBF or a diff.
    """
    url = updates_url(ctx.extract)
    server = (
        MirroredReplicationServer(url, diffs_dir)
        if diffs_dir
        else ReplicationServer(url)
    )
    with server:
        return apply_diffs(server, ctx.pbf.path, ctx.pbf.path, local, remote.sequence)


def apply_diffs(
    server: ReplicationServer,
    source: Path,
    target: Path,
    position: ReplicationState,
    end: int,
) -> ReplicationState:
    """
    Write to ``target`` the PBF ``source``, at ``position``, with the diffs up to
    ``end`` applied. ``target`` may be ``source``: it is replaced only when complete.

    :return: The position of ``target``.
    :raises UpdateError: if a diff cannot be applied.
    """
    label = target.name
    while position.sequence < end:
        log.info(
            "%s: applying diffs %d -> %d, rewriting the PBF...",
            label,
            position.sequence,
            end,
        )
        with TemporaryDirectory(dir=target.parent) as tmp:
            new = PBF(Path(tmp) / target.name)
            applied = server.apply_diffs_to_file(
                str(source),
                str(new.path),
                position.sequence + 1,
                MAX_DIFF_SIZE,
                end_id=end,
            )
            # pyosmium omits the position if it cannot fetch the diff's timestamp.
            reached = new.replication_state() if applied else None
            if reached is None:
                raise UpdateError(f"{label}: cannot apply diff {position.sequence + 1}")
            os.replace(new.path, target)
        source, position = target, reached
        log.info("%s: updated to sequence %d", label, position.sequence)
    return position
