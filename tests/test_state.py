from datetime import UTC, datetime
from pathlib import Path

import osmium
import pytest

from geofabrik_sync.log import Logger, LogLevel
from geofabrik_sync.state import Context, ReplicationState

# Fixed level, so GEOSYNC_LOG_LEVEL cannot hide test logs; pytest decides what to show.
log = Logger(__name__, level=LogLevel.DEBUG)

# Real content of https://download.geofabrik.de/europe/italy/centro/updates/state.txt
GEOFABRIK_STATE = """\
# original OSM minutely replication sequence number 7419542
timestamp=2026-12-17T21\\:20\\:51Z
sequenceNumber=4062
"""

POSITION = ReplicationState(4062, datetime(2026, 12, 17, 21, 20, 51, tzinfo=UTC))


def write_pbf(path: Path, sequence: int | None = None) -> None:
    """Write a minimal PBF, optionally with a replication header."""
    header = osmium.io.Header()
    if sequence is not None:
        header.set("osmosis_replication_base_url", "https://example.org/updates")
        header.set("osmosis_replication_sequence_number", str(sequence))
        header.set("osmosis_replication_timestamp", "2026-12-17T21:20:51Z")
    with osmium.SimpleWriter(str(path), header=header) as writer:
        writer.add_node(osmium.osm.mutable.Node(id=1, location=(12.5, 41.9)))
    log.info(
        "Wrote test PBF: %s (replication header: %s)",
        path.name,
        f"sequence {sequence}" if sequence is not None else "none",
    )


def list_files(folder: Path) -> list[str]:
    """Names of the files in ``folder``, hidden ones included."""
    return sorted(p.name for p in folder.iterdir())


def test_parse_geofabrik_state() -> None:
    log.info("Input text:\n%s", GEOFABRIK_STATE)
    state = ReplicationState.parse(GEOFABRIK_STATE)
    log.info("parse() returned: %r", state)
    assert state == POSITION


def test_parse_rejects_incomplete_file() -> None:
    text = "timestamp=2026-12-17T21\\:20\\:51Z\n"
    log.info("Text without sequenceNumber: %r", text)
    with pytest.raises(ValueError) as error:
        ReplicationState.parse(text)
    log.info("Raised as expected: %s", error.value)


def test_to_text_round_trip() -> None:
    text = POSITION.to_text()
    log.info("to_text() produced:\n%s", text)
    state = ReplicationState.parse(text)
    log.info("parse() of that text returned: %r", state)
    assert state == POSITION


@pytest.mark.parametrize(
    ("extract", "zone"),
    [
        ("europe/italy", "italy"),
        ("europe/italy/centro", "centro"),
        ("/europe/germany/baden-wuerttemberg/freiburg-regbez/", "freiburg-regbez"),
    ],
)
def test_context_accepts_any_depth(tmp_path: Path, extract: str, zone: str) -> None:
    ctx = Context(extract, tmp_path)
    log.info("Extract %r -> normalized %r, zone %r", extract, ctx.extract, ctx.zone)
    log.info("PBF:        %s", ctx.pbf.path)
    log.info("State file: %s", ctx.state.path)
    log.info("Files created by the constructor: %s", list_files(tmp_path))
    assert ctx.zone == zone
    assert ctx.pbf.path == tmp_path / f"{zone}-latest.osm.pbf"
    assert ctx.state.path == tmp_path / f"{zone}-state.txt"


@pytest.mark.parametrize("extract", ["", "/", "europe//italy"])
def test_context_rejects_invalid_extract(tmp_path: Path, extract: str) -> None:
    log.info("Invalid extract: %r", extract)
    with pytest.raises(ValueError) as error:
        Context(extract, tmp_path)
    log.info("Raised as expected: %s", error.value)


def test_zones_in_same_folder_do_not_collide(tmp_path: Path) -> None:
    Context("europe/italy/centro", tmp_path).state.save(POSITION)
    log.info("Saved the Centro state. Files present: %s", list_files(tmp_path))
    sud = Context("europe/italy/sud", tmp_path).state.load()
    log.info("State loaded for Sud: %r", sud)
    assert sud is None


def test_local_state_without_pbf_is_none(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    ctx.state.save(POSITION)  # a state file alone does not count
    log.info("Files present (state file only): %s", list_files(tmp_path))
    log.info("Does the PBF exist? %s", ctx.pbf.exists())
    result = ctx.local_state()
    log.info("local_state() -> %r", result)
    assert result is None


def test_local_state_prefers_pbf_header(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    write_pbf(ctx.pbf.path, sequence=4062)
    ctx.state.save(ReplicationState(4000, POSITION.timestamp))  # stale state file
    log.info("PBF header:          %r", ctx.pbf.replication_state())
    log.info("State file (stale):  %r", ctx.state.load())
    result = ctx.local_state()
    log.info("local_state() -> %r (the header must win)", result)
    assert result == POSITION


def test_local_state_falls_back_to_state_file(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    write_pbf(ctx.pbf.path)  # no replication header
    ctx.state.save(POSITION)
    log.info("PBF header: %r", ctx.pbf.replication_state())
    log.info("State file: %r", ctx.state.load())
    result = ctx.local_state()
    log.info("local_state() -> %r (must fall back to the state file)", result)
    assert result == POSITION


def test_save_leaves_no_temporary_files(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    ctx.state.save(POSITION)
    log.info("Contents of %s:\n%s", ctx.state.path.name, ctx.state.path.read_text())
    files = list_files(tmp_path)
    log.info("Files present after save(): %s", files)
    assert files == ["centro-state.txt"]
