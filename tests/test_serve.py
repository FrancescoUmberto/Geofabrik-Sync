"""``geosync serve`` tests. Docker is a fake: Overpass has its own tests."""

import importlib
from pathlib import Path

import pytest

from geosync import serve, stop_overpass
from geosync.config import ConfigError, OverpassConfig
from geosync.overpass import overpass
from geosync.state import BZ2
from tests.test_state import BBOX, ids, write_area

Call = tuple[str, OverpassConfig, str]


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[Call]:
    """What ``serve`` asks of Overpass: the BZ2, the settings and the owner."""
    recorded: list[Call] = []

    def update_overpass(bz2: BZ2, config: OverpassConfig, owner: str) -> bool:
        recorded.append((bz2.path.name, config, owner))
        return True

    monkeypatch.setattr(overpass, "update_overpass", update_overpass)
    return recorded


@pytest.fixture
def source(tmp_path: Path) -> Path:
    path = tmp_path / "centro-rec-4060.osm.pbf"
    write_area(path)
    return path


def test_serve_converts_next_to_the_file_and_takes_over(
    calls: list[Call], source: Path
) -> None:
    bz2 = serve(source, port=8080)
    assert bz2 == source.with_name("centro-rec-4060.osm.bz2")
    assert ids(bz2) == ["n1", "n2", "n3", "w10", "w11", "r20", "r21", "r22"]
    assert calls == [(bz2.name, OverpassConfig(port=8080), overpass.SERVE)]


def test_serve_an_area(calls: list[Call], source: Path) -> None:
    bz2 = serve(source, [12, 41, 13, 42])
    assert bz2.name == "centro-rec-4060_12_41_13_42.osm.bz2"
    assert ids(bz2) == ["n1", "n2", "w10", "r20", "r22"]


def test_serve_again_does_not_convert_again(calls: list[Call], source: Path) -> None:
    bz2 = serve(source, BBOX)
    before = bz2.stat().st_mtime_ns
    serve(source, BBOX)
    assert bz2.stat().st_mtime_ns == before
    assert len(calls) == 2  # Overpass decides by itself whether to rebuild


def test_serve_errors(
    calls: list[Call], source: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(FileNotFoundError):
        serve(source.with_name("missing.osm.pbf"))
    with pytest.raises(ConfigError, match="TCP port"):
        serve(source, port=0)
    module = importlib.import_module("geosync.serve")  # geosync.serve is the function
    monkeypatch.setattr(module, "overpass_installed", lambda: False)
    with pytest.raises(RuntimeError, match=r"geosync\[overpass\]"):
        serve(source)
    with pytest.raises(RuntimeError, match=r"geosync\[overpass\]"):
        stop_overpass()
    assert calls == []


def test_stop_stops_whoever_started_it(monkeypatch: pytest.MonkeyPatch) -> None:
    received = []

    def stop(keep_served: bool = False) -> bool:
        received.append(keep_served)
        return True

    monkeypatch.setattr(overpass, "stop_overpass", stop)
    assert stop_overpass() is True
    assert received == [False]
