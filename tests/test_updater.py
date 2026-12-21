"""Updater tests. pyosmium really runs, against a small replica served locally."""

import gzip
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import osmium
import pytest
import requests

from geofabrik_sync.geofabrik import updater
from geofabrik_sync.log import Logger, LogLevel
from geofabrik_sync.state import Context, ReplicationState
from tests.test_state import list_files, write_pbf

log = Logger(__name__, level=LogLevel.DEBUG)

LAST = 5  # the replica publishes diffs 2 to 5; diff N creates node N


def state_text(sequence: int) -> str:
    return (
        f"timestamp=2026-12-{sequence:02d}T00\\:00\\:00Z\nsequenceNumber={sequence}\n"
    )


REMOTE = ReplicationState.parse(state_text(LAST))


@pytest.fixture
def replica(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Serve a replica over HTTP and return its folder, so tests can break it."""
    folder = tmp_path / "replica"
    diffs = folder / "000" / "000"
    diffs.mkdir(parents=True)
    (folder / "state.txt").write_text(state_text(LAST))
    for n in range(2, LAST + 1):
        (diffs / f"{n:03d}.state.txt").write_text(state_text(n))
        xml = (
            f'<osmChange version="0.6"><create><node id="{n}" version="1" '
            'timestamp="2026-12-01T00:00:00Z" lat="41.9" lon="12.5"/></create>'
            "</osmChange>"
        )
        (diffs / f"{n:03d}.osc.gz").write_bytes(gzip.compress(xml.encode()))

    handler = partial(SimpleHTTPRequestHandler, directory=str(folder))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}"
        monkeypatch.setattr(updater, "updates_url", lambda extract: url)
        yield folder
        server.shutdown()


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


def nodes(ctx: Context) -> list[int]:
    ids = [obj.id for obj in osmium.FileProcessor(str(ctx.pbf.path))]
    log.info("Nodes in the PBF: %s", ids)
    return ids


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
    caplog.set_level("INFO", logger="geofabrik_sync.geofabrik.updater")
    monkeypatch.setattr(updater, "MAX_DIFF_SIZE", max_size)
    assert update(ctx) == REMOTE
    assert ctx.pbf.replication_state() == REMOTE
    assert nodes(ctx) == [1, 2, 3, 4, 5]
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
    assert nodes(ctx) == [1, 2, 3]
    assert ctx.pbf.replication_state() == ReplicationState.parse(state_text(3))


def test_update_error_is_not_a_runtime_error() -> None:
    """RuntimeError means a corrupt file, and will trigger a full download."""
    assert not issubclass(updater.UpdateError, RuntimeError)
