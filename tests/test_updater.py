"""Updater tests. pyosmium really runs, against a small replica served locally."""

from pathlib import Path

import pytest
import requests

from geosync.geofabrik import updater
from geosync.log import Logger, LogLevel
from geosync.state import Context, ReplicationState
from tests.conftest import REMOTE, nodes, state_text
from tests.test_state import list_files, write_pbf

log = Logger(__name__, level=LogLevel.DEBUG)


@pytest.fixture
def ctx(tmp_path: Path) -> Context:
    """An extract whose PBF is at sequence 1 and contains only node 1."""
    ctx = Context("europe/italy/centro", tmp_path / "data")
    ctx.pbf.path.parent.mkdir()
    write_pbf(ctx.pbf.path, sequence=1)
    return ctx


def update(ctx: Context) -> ReplicationState:
    local = ReplicationState(1, REMOTE.timestamp)
    return updater.update_pbf(ctx, local, REMOTE)


@pytest.mark.parametrize(
    ("max_size", "rounds"),
    [(updater.MAX_DIFF_SIZE, 1), (0.001, 4)],  # in kB: 0.001 fits one diff per round
)
def test_update_reaches_the_remote_position(
    replica: Path,
    ctx: Context,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    max_size: float,
    rounds: int,
) -> None:
    caplog.set_level("INFO", logger="geosync.geofabrik.updater")
    monkeypatch.setattr(updater, "MAX_DIFF_SIZE", max_size)
    assert update(ctx) == REMOTE
    assert ctx.pbf.replication_state() == REMOTE
    assert nodes(ctx.pbf.path) == [1, 2, 3, 4, 5]
    assert caplog.text.count("updated to sequence") == rounds
    assert list_files(ctx.pbf.path.parent) == [ctx.pbf.path.name]


def test_already_up_to_date_does_nothing(ctx: Context) -> None:
    before = ctx.pbf.path.read_bytes()
    assert updater.update_pbf(ctx, REMOTE, REMOTE) == REMOTE
    assert ctx.pbf.path.read_bytes() == before


@pytest.mark.parametrize(
    ("broken", "content", "error"),
    [
        ("replica/000/000/002.osc.gz", None, requests.HTTPError),
        ("replica/000/000/002.osc.gz", b"garbage", RuntimeError),
        ("replica/000/000/005.state.txt", None, updater.UpdateError),
        ("replica/state.txt", None, updater.UpdateError),
        ("data/centro-latest.osm.pbf", b"garbage", RuntimeError),
    ],
    ids=["missing diff", "corrupt diff", "no timestamp", "no server state", "bad PBF"],
)
def test_failure_leaves_the_pbf_untouched(
    replica: Path,
    ctx: Context,
    tmp_path: Path,
    broken: str,
    content: bytes | None,
    error: type[Exception],
) -> None:
    if content is None:
        (tmp_path / broken).unlink()
    else:
        (tmp_path / broken).write_bytes(content)
    before = ctx.pbf.path.read_bytes()

    with pytest.raises(error) as raised:
        update(ctx)
    log.info("Raised as expected: %r", raised.value)
    assert ctx.pbf.path.read_bytes() == before
    assert list_files(ctx.pbf.path.parent) == [ctx.pbf.path.name]


def test_failure_midway_keeps_the_diffs_already_applied(
    replica: Path, ctx: Context
) -> None:
    (replica / "000" / "000" / "004.osc.gz").unlink()
    with pytest.raises(requests.HTTPError):
        update(ctx)
    assert nodes(ctx.pbf.path) == [1, 2, 3]
    assert ctx.pbf.replication_state() == ReplicationState.parse(state_text(3))


def test_update_error_is_not_a_runtime_error() -> None:
    """RuntimeError means a corrupt file, and will trigger a full download."""
    assert not issubclass(updater.UpdateError, RuntimeError)
