from collections.abc import Iterator
from pathlib import Path

import pytest

from geofabrik_sync.log import Logger, LogLevel
from geofabrik_sync.shared import atomic_write, download_url, state_url, updates_url

log = Logger(__name__, level=LogLevel.DEBUG)

BASE = "https://download.geofabrik.de"


@pytest.mark.parametrize(
    ("extract", "zone"),
    [
        ("europe/italy", "italy"),
        ("europe/italy/centro", "centro"),
        ("europe/germany/baden-wuerttemberg/freiburg-regbez", "freiburg-regbez"),
    ],
)
def test_urls_for_any_depth(extract: str, zone: str) -> None:
    urls = updates_url(extract), state_url(extract), download_url(extract)
    log.info("%s ->\n  %s\n  %s\n  %s", extract, *urls)
    assert urls == (
        f"{BASE}/{extract}/updates",
        f"{BASE}/{extract}/updates/state.txt",
        f"{BASE}/{extract}/{zone}-latest.osm.pbf",
    )


def test_state_url_belongs_to_the_zone_not_the_country() -> None:
    """Regression test: the Centro state used to be fetched from Italy's (5002)."""
    centro, italy = state_url("europe/italy/centro"), state_url("europe/italy")
    log.info("Centro: %s", centro)
    log.info("Italy:  %s", italy)
    assert centro == f"{BASE}/europe/italy/centro/updates/state.txt"
    assert centro != italy


def test_state_url_is_inside_updates_url() -> None:
    extract = "europe/italy/centro"
    assert state_url(extract) == updates_url(extract) + "/state.txt"


def test_atomic_write_creates_file_and_folders(tmp_path: Path) -> None:
    target = tmp_path / "a" / "b" / "file.bin"
    atomic_write(target, [b"hello ", b"world"])
    log.info("Wrote %s: %r", target, target.read_bytes())
    assert target.read_bytes() == b"hello world"
    assert sorted(p.name for p in target.parent.iterdir()) == ["file.bin"]


def test_atomic_write_interrupted_keeps_old_file(tmp_path: Path) -> None:
    target = tmp_path / "file.bin"
    target.write_bytes(b"old")

    def broken() -> Iterator[bytes]:
        yield b"new data, half"
        raise ConnectionError("connection dropped")

    with pytest.raises(ConnectionError):
        atomic_write(target, broken())
    files = sorted(p.name for p in tmp_path.iterdir())
    log.info("After the interrupted write: %r, files %s", target.read_bytes(), files)
    assert target.read_bytes() == b"old"
    assert files == ["file.bin"]  # the temporary file was removed
