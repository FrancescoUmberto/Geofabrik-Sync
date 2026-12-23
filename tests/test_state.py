import logging
import os
from datetime import UTC, datetime
from pathlib import Path

import osmium
import pytest

from geosync.log import Logger, LogLevel
from geosync.state import PBF, BBox, Context, ReplicationState

# Fixed level, so GEOSYNC_LOG_LEVEL cannot hide test logs; pytest decides what to show.
log = Logger(__name__, level=LogLevel.DEBUG)

# Real content of https://download.geofabrik.de/europe/italy/centro/updates/state.txt
GEOFABRIK_STATE = """\
# original OSM minutely replication sequence number 7419542
timestamp=2026-12-17T21\\:20\\:51Z
sequenceNumber=4062
"""

POSITION = ReplicationState(4062, datetime(2026, 12, 17, 21, 20, 51, tzinfo=UTC))


def write_pbf(
    path: Path, sequence: int | None = None, timestamp: str = "2026-12-17T21:20:51Z"
) -> None:
    """Write a minimal PBF, optionally with a replication header."""
    header = osmium.io.Header()
    if sequence is not None:
        header.set("osmosis_replication_base_url", "https://example.org/updates")
        header.set("osmosis_replication_sequence_number", str(sequence))
        header.set("osmosis_replication_timestamp", timestamp)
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
    log.info("PBF: %s", ctx.pbf.path)
    log.info("Files created by the constructor: %s", list_files(tmp_path))
    assert ctx.zone == zone
    assert ctx.pbf.path == tmp_path / f"{zone}-latest.osm.pbf"


@pytest.mark.parametrize("extract", ["", "/", "europe//italy"])
def test_context_rejects_invalid_extract(tmp_path: Path, extract: str) -> None:
    log.info("Invalid extract: %r", extract)
    with pytest.raises(ValueError) as error:
        Context(extract, tmp_path)
    log.info("Raised as expected: %s", error.value)


def test_local_state_without_pbf_is_none(tmp_path: Path) -> None:
    assert Context("europe/italy/centro", tmp_path).local_state() is None


def test_missing_pbf_warns_about_files_with_another_name(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    for name in ("centro-261217.osm.pbf", "sud-latest.osm.pbf", "centro.txt"):
        (tmp_path / name).touch()
    assert Context("europe/italy/centro", tmp_path).local_state() is None
    warnings = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    log.info("Warnings: %s", warnings)
    assert warnings == [
        "europe/italy/centro: found centro-261217.osm.pbf, rename it to "
        "centro-latest.osm.pbf to update it instead of downloading"
    ]


@pytest.mark.parametrize(("sequence", "expected"), [(4062, POSITION), (None, None)])
def test_local_state_comes_from_the_pbf_header(
    tmp_path: Path, sequence: int | None, expected: ReplicationState | None
) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    write_pbf(ctx.pbf.path, sequence)
    result = ctx.local_state()
    log.info("local_state() -> %r", result)
    assert result == expected


def test_bz2_has_the_content_of_the_pbf_without_its_position(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    write_pbf(ctx.pbf.path, 4062)
    ctx.bz2.convert_from(ctx.pbf)
    nodes = [
        (n.id, n.location.lon, n.location.lat)
        for n in osmium.FileProcessor(str(ctx.bz2.path))
        if isinstance(n, osmium.osm.Node)
    ]
    log.info("Nodes in %s: %s", ctx.bz2.path.name, nodes)
    assert nodes == [(1, 12.5, 41.9)]
    assert PBF(ctx.bz2.path).replication_state() is None  # XML has no header
    assert list_files(tmp_path) == ["centro-latest.osm.bz2", "centro-latest.osm.pbf"]


def test_bz2_is_outdated_if_missing_or_older_than_the_pbf(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    write_pbf(ctx.pbf.path, 4062)
    assert ctx.bz2.outdated(ctx.pbf)  # missing
    ctx.bz2.convert_from(ctx.pbf)
    assert not ctx.bz2.outdated(ctx.pbf)  # converted after the PBF
    os.utime(ctx.pbf.path)  # the PBF changes again
    ctx.bz2.path.touch()
    old = ctx.pbf.path.stat().st_mtime_ns - 1
    os.utime(ctx.bz2.path, ns=(old, old))
    assert ctx.bz2.outdated(ctx.pbf)


BBOX = BBox(12.0, 41.0, 13.0, 42.0)


def write_area(path: Path) -> None:
    """
    A PBF around ``BBOX``: node 1 inside, 2 and 3 outside; way 10 crosses the border
    (1-2), way 11 is outside (2-3); relations use way 10 (20), node 3 (21), node 1 (22).
    """
    mutable = osmium.osm.mutable
    with osmium.SimpleWriter(str(path)) as writer:
        for id, location in ((1, (12.5, 41.5)), (2, (13.5, 41.5)), (3, (14.0, 41.5))):
            writer.add_node(mutable.Node(id=id, location=location))
        writer.add_way(mutable.Way(id=10, nodes=[1, 2], tags={"highway": "road"}))
        writer.add_way(mutable.Way(id=11, nodes=[2, 3]))
        writer.add_relation(mutable.Relation(id=20, members=[("w", 10, "")]))
        writer.add_relation(mutable.Relation(id=21, members=[("n", 3, "")]))
        writer.add_relation(mutable.Relation(id=22, members=[("n", 1, "")]))


def ids(path: Path) -> list[str]:
    return [f"{obj.type_str()}{obj.id}" for obj in osmium.FileProcessor(str(path))]


def test_bz2_with_bbox_keeps_the_area_and_whole_ways(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path, BBOX)
    write_area(ctx.pbf.path)
    ctx.bz2.convert_from(ctx.pbf)
    log.info("Kept in %s: %s", ctx.bz2.path.name, ids(ctx.bz2.path))
    assert ctx.bz2.path.name == "centro-latest_12_41_13_42.osm.bz2"
    # node 2 is outside, but way 10 needs it; way 11 and relation 21 are outside
    assert ids(ctx.bz2.path) == ["n1", "n2", "w10", "r20", "r22"]


@pytest.mark.parametrize(
    "values",
    [(13, 41, 12, 42), (12, 42, 13, 41), (-181, 41, 13, 42), (12, 41, 13, 91)],
)
def test_invalid_bbox(values: tuple[float, float, float, float]) -> None:
    with pytest.raises(ValueError, match="Invalid bbox") as error:
        BBox(*values)
    log.info("Raised as expected: %s", error.value)


def test_bz2_from_a_corrupt_pbf_raises_and_writes_nothing(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    ctx.pbf.path.write_bytes(b"garbage")
    with pytest.raises(RuntimeError) as error:
        ctx.bz2.convert_from(ctx.pbf)
    log.info("Raised as expected: %s", error.value)
    assert list_files(tmp_path) == ["centro-latest.osm.pbf"]


def test_local_state_of_a_corrupt_pbf_raises(tmp_path: Path) -> None:
    ctx = Context("europe/italy/centro", tmp_path)
    ctx.pbf.path.write_bytes(b"garbage")
    with pytest.raises(RuntimeError) as error:
        ctx.local_state()
    log.info("Raised as expected: %s", error.value)
