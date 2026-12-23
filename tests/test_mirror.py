"""Mirror tests. pyosmium really runs, against the replica served by conftest."""

import inspect
from pathlib import Path

import pytest
import requests
from osmium.replication.server import ReplicationServer

from geosync.geofabrik import updater
from geosync.geofabrik.mirror import (
    MirroredReplicationServer,
    diff_path,
    local_states,
    remove_up_to,
    state_path,
)
from geosync.log import Logger, LogLevel
from geosync.state import Context, ReplicationState
from tests.conftest import LAST, REMOTE, nodes, state_text
from tests.test_state import write_pbf

log = Logger(__name__, level=LogLevel.DEBUG)

START = ReplicationState.parse(state_text(1))


@pytest.fixture
def ctx(tmp_path: Path) -> Context:
    """An extract whose PBF is at sequence 1 and contains only node 1."""
    ctx = Context("europe/italy/centro", tmp_path / "data")
    ctx.pbf.path.parent.mkdir()
    write_pbf(ctx.pbf.path, sequence=1)
    return ctx


def update(ctx: Context) -> ReplicationState:
    return updater.update_pbf(ctx, START, REMOTE, ctx.diffs_dir)


def test_pyosmium_still_has_the_methods_we_replace() -> None:
    """If pyosmium renames or reshapes them, the mirror would silently do nothing."""

    def parameters(name: str) -> list[str]:
        return list(inspect.signature(getattr(ReplicationServer, name)).parameters)

    assert parameters("get_diff_block") == ["self", "seq"]
    assert parameters("get_state_info") == ["self", "seq", "retries"]
    assert "end_id" in parameters("apply_diffs_to_file")


def test_applied_diffs_are_kept_with_their_states(replica: Path, ctx: Context) -> None:
    assert update(ctx) == REMOTE
    assert nodes(ctx.pbf.path) == [1, 2, 3, 4, 5]
    states = local_states(ctx.diffs_dir)
    assert sorted(states) == list(range(2, LAST + 1))
    assert states[3] == ReplicationState.parse(state_text(3))
    assert all(diff_path(ctx.diffs_dir, n).exists() for n in states)


def test_kept_diffs_are_read_from_disk(replica: Path, ctx: Context) -> None:
    """pyosmium goes through the replaced methods: the replica's diffs are gone."""
    update(ctx)
    for n in range(2, LAST + 1):
        (replica / "000" / "000" / f"{n:03d}.osc.gz").unlink()
    ctx.pbf.path.unlink()
    write_pbf(ctx.pbf.path, sequence=1)
    assert update(ctx) == REMOTE
    assert nodes(ctx.pbf.path) == [1, 2, 3, 4, 5]


def test_a_diff_without_state_is_not_kept(replica: Path, ctx: Context) -> None:
    (replica / "000" / "000" / "004.state.txt").unlink()
    with pytest.raises(updater.UpdateError):
        update(ctx)
    assert ctx.pbf.replication_state() == ReplicationState.parse(state_text(3))
    assert sorted(local_states(ctx.diffs_dir)) == [2, 3]
    assert not diff_path(ctx.diffs_dir, 4).exists()


def test_offline_uses_only_the_folder(replica: Path, ctx: Context) -> None:
    update(ctx)
    offline = MirroredReplicationServer("http://127.0.0.1:9", ctx.diffs_dir, True)
    newest = offline.get_state_info()
    assert newest is not None and newest.sequence == LAST
    assert offline.get_state_info(LAST + 1) is None
    with pytest.raises(FileNotFoundError):
        offline.get_diff_block(LAST + 1)


def test_offline_empty_folder_has_no_state(tmp_path: Path) -> None:
    assert (
        MirroredReplicationServer("http://x", tmp_path, True).get_state_info() is None
    )


def test_online_latest_state_is_always_remote(replica: Path, ctx: Context) -> None:
    update(ctx)
    (replica / "state.txt").write_text(state_text(LAST + 1))
    with MirroredReplicationServer(updater.updates_url(""), ctx.diffs_dir) as server:
        latest = server.get_state_info()
    assert latest is not None and latest.sequence == LAST + 1


def test_remove_up_to(replica: Path, ctx: Context) -> None:
    update(ctx)
    remove_up_to(ctx.diffs_dir, 3)
    assert sorted(local_states(ctx.diffs_dir)) == [4, 5]
    assert not diff_path(ctx.diffs_dir, 3).exists()
    assert not state_path(ctx.diffs_dir, 2).exists()


def test_failed_download_is_not_kept(replica: Path, ctx: Context) -> None:
    (replica / "000" / "000" / "002.osc.gz").unlink()
    with pytest.raises(requests.HTTPError):
        update(ctx)
    assert not diff_path(ctx.diffs_dir, 2).exists()
