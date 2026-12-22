import os
from dataclasses import dataclass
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


class BZ2:
    """
    OSM XML compressed with bzip2: the format Overpass imports.

    XML has no replication header, so the file does not know its position: it is
    the position of the PBF it was converted from.
    """

    def __init__(self, path: Path) -> None:
        self.path: Path = path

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
        with TemporaryDirectory(dir=self.path.parent) as tmp:
            new = Path(tmp) / self.path.name
            # The total is unknown: the counter shows objects written and their kind.
            count = 0
            with (
                osmium.SimpleWriter(str(new)) as writer,
                tqdm(desc=new.name, unit=" obj", unit_scale=True, disable=None) as bar,
            ):
                for obj in osmium.FileProcessor(str(pbf.path)):
                    writer.add(obj)
                    count += 1
                    if count % PROGRESS_STEP == 0:
                        bar.update(PROGRESS_STEP)
                        bar.set_postfix_str(KINDS.get(obj.type_str(), ""))
                bar.set_postfix_str("done", refresh=False)
                bar.update(count % PROGRESS_STEP)
            os.replace(new, self.path)
        log.info("Converted %s", self.path.name)


class Context:
    def __init__(self, extract: str, data_dir: Path) -> None:
        """
        Initialize the Context. No I/O happens here.

        :param extract: Geofabrik path of the extract, any depth
            (e.g. "europe/italy", "europe/italy/centro").
        :param data_dir: Folder holding the extract's ``{zone}-latest.osm.pbf`` and
            ``{zone}-latest.osm.bz2``, where ``zone`` is the last segment of
            ``extract``.
        :raises ValueError: if ``extract`` is empty or has empty segments.
        """
        self.extract: str = normalize_extract(extract)
        self.zone: str = self.extract.split("/")[-1]
        data_dir = Path(data_dir).absolute()
        self.pbf: PBF = PBF(data_dir / f"{self.zone}-latest.osm.pbf")
        self.bz2: BZ2 = BZ2(data_dir / f"{self.zone}-latest.osm.bz2")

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
        for other in sorted(folder.glob(f"{self.zone}-*.osm.pbf")):
            log.warning(
                "%s: found %s, rename it to %s to update it instead of downloading",
                self.extract,
                other.name,
                name,
            )
