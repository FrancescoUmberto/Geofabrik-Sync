"""
A local copy of the diffs, laid out as on the server: ``000/004/063.osc.gz`` and
``000/004/063.state.txt``.

``MirroredReplicationServer`` is the pyosmium ``ReplicationServer`` with two methods
replaced, ``get_diff_block`` and ``get_state_info``: everything that applies the
diffs is pyosmium's own. ``tests/test_mirror.py`` fails if pyosmium stops calling
them.
"""

from pathlib import Path
from typing import cast

import requests
from osmium.replication.server import OsmosisState, ReplicationServer

from ..shared import atomic_write
from ..state import ReplicationState


class MirroredReplicationServer(ReplicationServer):
    """
    A ``ReplicationServer`` that keeps every diff it fetches, with its state, in
    ``folder``. Diffs already there are read from disk. The state is saved first,
    so every diff on disk has one: restoring by date needs its timestamp.

    :param offline: Never use the network: only the diffs in ``folder`` exist, and
        the newest of them is the server's latest state.
    """

    def __init__(self, url: str, folder: Path, offline: bool = False) -> None:
        super().__init__(url)
        self.folder = folder
        self.offline = offline

    def get_diff_block(self, seq: int) -> str:
        path = diff_path(self.folder, seq)
        if path.exists() or self.offline:
            data = path.read_bytes()  # offline, a missing diff is an error
        else:
            if self.get_state_info(seq) is None:
                # Like a failed download: pyosmium applies the diffs before this one.
                raise requests.RequestException(f"no state for diff {seq}")
            data = cast(bytes, super().get_diff_block(seq))
            atomic_write(path, [data])
        # pyosmium annotates str, but passes the raw bytes along.
        return cast(str, data)

    def get_state_info(
        self, seq: int | None = None, retries: int = 2
    ) -> OsmosisState | None:
        if seq is None and self.offline:
            seq = max(local_states(self.folder), default=None)
            if seq is None:
                return None
        if seq is None:
            return super().get_state_info(None, retries)  # latest: always remote

        path = state_path(self.folder, seq)
        if path.exists():
            state = ReplicationState.parse(path.read_text())
            return OsmosisState(state.sequence, state.timestamp)
        if self.offline:
            return None
        info = super().get_state_info(seq, retries)
        if info is not None:
            stamp = info.timestamp.strftime("%Y-%m-%dT%H\\:%M\\:%SZ")
            text = f"sequenceNumber={info.sequence}\ntimestamp={stamp}\n"
            atomic_write(path, [text.encode()])
        return info


def diff_path(folder: Path, seq: int) -> Path:
    return _path(folder, seq, "osc.gz")


def state_path(folder: Path, seq: int) -> Path:
    return _path(folder, seq, "state.txt")


def local_states(folder: Path) -> dict[int, ReplicationState]:
    """The position of every diff in ``folder``, by sequence."""
    states = {}
    for path in folder.glob("[0-9][0-9][0-9]/[0-9][0-9][0-9]/*.state.txt"):
        state = ReplicationState.parse(path.read_text())
        states[state.sequence] = state
    return states


def remove_up_to(folder: Path, seq: int) -> None:
    """Delete the diffs, and their states, up to ``seq`` included."""
    for path in folder.glob("[0-9][0-9][0-9]/[0-9][0-9][0-9]/*"):
        number = path.parent.parent.name + path.parent.name + path.name.split(".")[0]
        if number.isdigit() and int(number) <= seq:
            path.unlink()


def _path(folder: Path, seq: int, suffix: str) -> Path:
    digits = f"{seq:09d}"
    return folder / digits[:3] / digits[3:6] / f"{digits[6:]}.{suffix}"
