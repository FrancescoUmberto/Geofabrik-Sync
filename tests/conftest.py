"""Shared by the updater, mirror and history tests: a diff server, run locally."""

import gzip
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

import osmium
import pytest

from geosync.geofabrik import updater
from geosync.log import Logger, LogLevel
from geosync.state import ReplicationState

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


def nodes(pbf: Path) -> list[int]:
    ids = [obj.id for obj in osmium.FileProcessor(str(pbf))]
    log.info("Nodes in %s: %s", pbf.name, ids)
    return ids
