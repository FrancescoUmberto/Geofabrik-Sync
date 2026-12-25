import os
import shutil
import subprocess
from collections.abc import Iterator, Sequence
from dataclasses import astuple, dataclass
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import osmium
from osmium.replication.utils import get_replication_header
from tqdm import tqdm

from .log import Logger
from .shared import normalize_extract

log = Logger(__name__)

PROGRESS_STEP = 100_000  # objects between updates of the conversion counter
KINDS = {"n": "nodes", "w": "ways", "r": "relations"}

OSMEntity = (
    osmium.osm.Node
    | osmium.osm.Way
    | osmium.osm.Relation
    | osmium.osm.Area
    | osmium.osm.Changeset
)


@dataclass(frozen=True)
class ReplicationState:
    """A position in an extract's diff sequence."""

    sequence: int
    timestamp: datetime

    @classmethod
    def parse(cls, text: str) -> "ReplicationState":
        """
        Parse a Geofabrik ``state.txt`` (Java properties: ``#`` comments, ``\\:``).

        :raises ValueError: if a key is missing or a value is malformed.
        """
        values: dict[str, str] = {}
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().replace("\\:", ":")
        try:
            sequence = int(values["sequenceNumber"])
            timestamp = datetime.fromisoformat(values["timestamp"])
        except (KeyError, ValueError) as e:
            raise ValueError(f"Invalid state file: {e}") from e
        log.debug("Parsed state: sequence %d, timestamp %s", sequence, timestamp)
        return cls(sequence, timestamp)


class PBF:
    def __init__(self, path: Path) -> None:
        self.path: Path = path

    def exists(self) -> bool:
        return self.path.exists()

    def replication_state(self) -> ReplicationState | None:
        """
        Read the replication position from the PBF header.

        :return: None if the file is missing or its header has no position.
        :raises RuntimeError: if osmium cannot read the file (e.g. corrupted).
        """
        if not self.exists():
            log.debug("PBF %s does not exist", self.path)
            return None
        header = get_replication_header(str(self.path))
        if header.sequence is None or header.timestamp is None:
            log.debug("PBF %s has no replication position in its header", self.path)
            return None
        log.debug(
            "PBF %s header: sequence %d, timestamp %s",
            self.path,
            header.sequence,
            header.timestamp,
        )
        return ReplicationState(header.sequence, header.timestamp)


@dataclass(frozen=True)
class BBox:
    """An area in WGS84 degrees, as ``min_lon, min_lat, max_lon, max_lat``."""

    min_lon: float
    min_lat: float
    max_lon: float
    max_lat: float

    def __post_init__(self) -> None:
        lon_ok = -180 <= self.min_lon < self.max_lon <= 180
        lat_ok = -90 <= self.min_lat < self.max_lat <= 90
        if not (lon_ok and lat_ok):
            raise ValueError(
                f"Invalid bbox: {list(astuple(self))}; expected [min_lon, min_lat, "
                "max_lon, max_lat], with min < max, lon in -180..180, lat in -90..90"
            )

    def __str__(self) -> str:
        return "_".join(f"{v:g}" for v in astuple(self))

    def contains(self, location: osmium.osm.Location) -> bool:
        return (
            location.valid()
            and self.min_lon <= location.lon <= self.max_lon
            and self.min_lat <= location.lat <= self.max_lat
        )


def as_bbox(value: "BBox | Sequence[float]") -> BBox:
    """A ``BBox``, from itself or from ``[min_lon, min_lat, max_lon, max_lat]``."""
    if isinstance(value, BBox):
        return value
    if len(value) != 4:
        raise ValueError(f"Invalid bbox: {list(value)}; expected 4 numbers")
    return BBox(*value)


def _read(pbf: PBF, label: str) -> Iterator[OSMEntity]:
    """
    Yield the objects of ``pbf`` while counting them in the terminal, with their
    kind. The total is unknown, so there is no percentage.
    """
    count = 0
    with tqdm(desc=label, unit=" obj", unit_scale=True, disable=None) as bar:
        for obj in osmium.FileProcessor(str(pbf.path)):
            yield obj
            count += 1
            if count % PROGRESS_STEP == 0:
                bar.update(PROGRESS_STEP)
                bar.set_postfix_str(KINDS.get(obj.type_str(), ""))
        bar.set_postfix_str("done", refresh=False)
        bar.update(count % PROGRESS_STEP)


def _select_bbox(pbf: PBF, bbox: BBox) -> dict[str, set[int]]:
    """
    IDs of the nodes in ``bbox``, the ways using them with all their nodes, and the
    relations using either: ``{"n": ..., "w": ..., "r": ...}``.

    Like the ``complete_ways`` strategy of ``osmium extract``: ways stay whole, while
    relations keep only the members selected anyway. Relies on the usual order of
    OSM files (nodes, ways, relations). IDs are kept in Python sets: for an area they
    take far less memory than ``osmium.index.IdSet``, which allocates blocks across
    the whole ID range.
    """
    nodes: set[int] = set()
    way_nodes: set[int] = set()  # outside the bbox, but needed by selected ways
    ways: set[int] = set()
    relations: set[int] = set()
    for obj in _read(pbf, "selecting"):
        if isinstance(obj, osmium.osm.Node):
            if bbox.contains(obj.location):
                nodes.add(obj.id)
        elif isinstance(obj, osmium.osm.Way):
            refs = [node.ref for node in obj.nodes]
            if any(ref in nodes for ref in refs):
                ways.add(obj.id)
                way_nodes.update(refs)
        elif isinstance(obj, osmium.osm.Relation) and any(
            (m.type == "n" and m.ref in nodes) or (m.type == "w" and m.ref in ways)
            for m in obj.members
        ):
            relations.add(obj.id)
    return {"n": nodes | way_nodes, "w": ways, "r": relations}


class BZ2:
    """
    OSM XML compressed with bzip2: the format Overpass imports.

    XML has no replication header, so the file does not know its position: it is
    the position of the PBF it was converted from.
    """

    def __init__(self, path: Path, bbox: BBox | None = None) -> None:
        """
        :param bbox: If given, only this area is kept (see ``_select_bbox``): it
            takes a second read of the PBF, but much less to write.
        """
        self.path: Path = path
        self.bbox: BBox | None = bbox

    def exists(self) -> bool:
        return self.path.exists()

    def outdated(self, pbf: PBF) -> bool:
        """
        Whether this file is missing or older than ``pbf``, so it must be converted.

        Comparing times is enough: the file appears only when its conversion is
        complete, so it is newer than the PBF it was converted from.
        """
        if not self.exists():
            return True
        return (
            pbf.exists() and self.path.stat().st_mtime_ns < pbf.path.stat().st_mtime_ns
        )

    def convert_from(self, pbf: PBF) -> None:
        """
        Write the content of ``pbf`` to this file, replacing it only when complete.

        :raises RuntimeError: if osmium cannot read the PBF (e.g. corrupted).
        """
        log.info("Converting %s to %s", pbf.path.name, self.path.name)
        write_area(pbf.path, self.path, self.bbox)
        log.info("Converted %s", self.path.name)


def write_area(source: Path, target: Path, bbox: BBox | None) -> None:
    """
    Write ``source``, or only the area ``bbox`` of it, to ``target``, in the format
    of its extension. ``target`` appears only when complete, without a replication
    header.

    With a bbox, osmium-tool (the ``osmium`` command) selects the area if it is
    installed, about 50 times faster; otherwise ``_select_bbox`` does, in Python.
    osmium-tool also keeps the relations that contain selected relations.

    :raises RuntimeError: if ``source`` cannot be read.
    """
    tool = shutil.which("osmium") if bbox else None
    with TemporaryDirectory(dir=target.parent) as tmp:
        new = Path(tmp) / target.name
        if bbox and tool:
            _osmium_extract(tool, source, new, bbox)
        else:
            if bbox:
                log.info("osmium-tool not found: selecting the area in Python, slower")
            selected = _select_bbox(PBF(source), bbox) if bbox else None
            with osmium.SimpleWriter(str(new)) as writer:
                for obj in _read(PBF(source), new.name):
                    if selected is None or obj.id in selected[obj.type_str()]:
                        writer.add(obj)
        os.replace(new, target)


def _osmium_extract(tool: str, source: Path, target: Path, bbox: BBox) -> None:
    box = ",".join(str(value) for value in astuple(bbox))
    command = [tool, "extract", "--strategy", "complete_ways", "--bbox", box]
    log.debug("Running %s", " ".join([*command, str(source)]))
    done = subprocess.run(
        [*command, "--output", str(target), str(source)],
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        raise RuntimeError(f"osmium extract failed: {done.stderr.strip()}")


class Context:
    def __init__(self, extract: str, data_dir: Path, bbox: BBox | None = None) -> None:
        """
        Initialize the Context. No I/O happens here.

        :param extract: Geofabrik path of the extract, any depth
            (e.g. "europe/italy", "europe/italy/centro").
        :param data_dir: Folder holding the extract's ``{zone}-latest.osm.pbf`` and
            ``{zone}-latest.osm.bz2``, where ``zone`` is the last segment of
            ``extract``; with history, also its bases, diffs and restored PBFs.
        :param bbox: Area kept in the BZ2. It is part of the file name, so changing
            it means a new file, converted again.
        :raises ValueError: if ``extract`` is empty or has empty segments.
        """
        self.extract: str = normalize_extract(extract)
        self.zone: str = self.extract.split("/")[-1]
        data_dir = Path(data_dir).absolute()
        self.pbf: PBF = PBF(data_dir / f"{self.zone}-latest.osm.pbf")
        bz2_name = f"{self.zone}-latest{f'_{bbox}' if bbox else ''}.osm.bz2"
        self.bz2: BZ2 = BZ2(data_dir / bz2_name, bbox)
        self.diffs_dir: Path = data_dir / f"{self.zone}-diffs"

    def base(self, sequence: int) -> PBF:
        """A history base: the PBF at ``sequence``, where a chain of diffs starts."""
        return PBF(self.pbf.path.with_name(f"{self.zone}-base-{sequence}.osm.pbf"))

    def bases(self) -> list[int]:
        """The sequences of the history bases on disk, oldest first."""
        prefix, suffix = f"{self.zone}-base-", ".osm.pbf"
        names = (p.name for p in self.pbf.path.parent.glob(f"{prefix}*{suffix}"))
        numbers = (name.removeprefix(prefix).removesuffix(suffix) for name in names)
        return sorted(int(n) for n in numbers if n.isdigit())

    def restored(self, sequence: int) -> PBF:
        """The PBF rebuilt by ``geosync.history.restore`` at ``sequence``."""
        return PBF(self.pbf.path.with_name(f"{self.zone}-rec-{sequence}.osm.pbf"))

    def local_state(self) -> ReplicationState | None:
        """
        Where the local PBF is in the diff sequence, according to its header.

        :return: None if there is no local PBF or its position is unknown,
            i.e. a full download is needed.
        :raises RuntimeError: if osmium cannot read the PBF (e.g. corrupted).
        """
        state = self.pbf.replication_state()
        if state is None:
            log.info("%s: no local position, a full download is needed", self.extract)
            if not self.pbf.exists():
                self._warn_about_other_pbfs()
        else:
            log.info("%s: local position %d", self.extract, state.sequence)
        return state

    def _warn_about_other_pbfs(self) -> None:
        """Point out files that are probably meant to be the PBF, under another name."""
        folder, name = self.pbf.path.parent, self.pbf.path.name
        history = (f"{self.zone}-base-", f"{self.zone}-rec-")
        for other in sorted(folder.glob(f"{self.zone}-*.osm.pbf")):
            if other.name.startswith(history):
                continue
            log.warning(
                "%s: found %s, rename it to %s to update it instead of downloading",
                self.extract,
                other.name,
                name,
            )
