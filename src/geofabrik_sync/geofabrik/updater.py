import os
from pathlib import Path
from tempfile import TemporaryDirectory

from osmium.replication.server import ReplicationServer

from ..log import Logger
from ..shared import updates_url
from ..state import PBF, Context, ReplicationState

log = Logger(__name__)

MAX_DIFF_SIZE = 512 * 1024  # kB of diffs held in memory; each round rewrites the PBF


class UpdateError(Exception):
    """Raised when the diffs cannot be applied now, but a retry may work."""


def update_pbf(
    ctx: Context, local: ReplicationState, remote: ReplicationState
) -> ReplicationState:
    """
    Apply to the local PBF the diffs between ``local`` and ``remote``.

    Each round replaces the PBF only when the new one is complete.

    :return: The new position of the PBF.
    :raises UpdateError: if the diffs cannot be downloaded.
    :raises requests.HTTPError: if the server does not have the next diff.
    :raises RuntimeError: if osmium cannot read the PBF or a diff.
    """
    pbf = ctx.pbf.path
    with ReplicationServer(updates_url(ctx.extract)) as server:
        while local.sequence < remote.sequence:
            log.info(
                "%s: applying diffs %d -> %d, rewriting the PBF...",
                ctx.extract,
                local.sequence,
                remote.sequence,
            )
            with TemporaryDirectory(dir=pbf.parent) as tmp:
                new = PBF(Path(tmp) / pbf.name)
                applied = server.apply_diffs_to_file(
                    str(pbf), str(new.path), local.sequence + 1, MAX_DIFF_SIZE
                )
                # pyosmium omits the position if it cannot fetch the diff's timestamp.
                position = new.replication_state() if applied else None
                if position is None:
                    raise UpdateError(
                        f"{ctx.extract}: cannot apply diff {local.sequence + 1}"
                    )
                os.replace(new.path, pbf)
            local = position
            log.info("%s: updated to sequence %d", ctx.extract, local.sequence)
    return local
