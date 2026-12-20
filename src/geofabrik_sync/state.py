from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from osmium.replication.utils import get_replication_header

from .log import Logger
from .shared import atomic_write

log = Logger(__name__)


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

    def to_text(self) -> str:
        """Serialize in the same format as Geofabrik's ``state.txt``."""
        ts = self.timestamp.astimezone(UTC).strftime("%Y-%m-%dT%H\\:%M\\:%SZ")
        return f"sequenceNumber={self.sequence}\ntimestamp={ts}\n"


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


class State:
    """The local state file of one extract: where its PBF is in the diff sequence."""

    def __init__(self, path: Path) -> None:
        self.path: Path = path

    def load(self) -> ReplicationState | None:
        """:return: None if the file does not exist yet (first run)."""
        if not self.path.exists():
            log.debug("State file %s does not exist (first run)", self.path)
            return None
        log.debug("Reading state file %s", self.path)
        return ReplicationState.parse(self.path.read_text())

    def save(self, state: ReplicationState) -> None:
        atomic_write(self.path, [state.to_text().encode()])
        log.info("Saved state file %s: sequence %d", self.path, state.sequence)


class Context:
    def __init__(self, extract: str, data_dir: Path) -> None:
        """
        Initialize the Context. No I/O happens here.

        :param extract: Geofabrik path of the extract, any depth
            (e.g. "europe/italy", "europe/italy/centro").
        :param data_dir: Folder holding the extract's files:
            ``{zone}-latest.osm.pbf`` and ``{zone}-state.txt``,
            where ``zone`` is the last segment of ``extract``.
        """
        parts = extract.strip("/").split("/")
        if any(not part for part in parts):
            raise ValueError(f"Invalid extract path: {extract!r}")
        self.extract: str = "/".join(parts)
        self.zone: str = parts[-1]
        data_dir = Path(data_dir).absolute()
        self.pbf: PBF = PBF(data_dir / f"{self.zone}-latest.osm.pbf")
        self.state: State = State(data_dir / f"{self.zone}-state.txt")

    def local_state(self) -> ReplicationState | None:
        """
        Where the local PBF is in the diff sequence.

        The PBF header is the source of truth, because it is written together with
        the data; the state file is only a fallback for PBFs without a header.

        :return: None if there is no local PBF or its position is unknown,
            i.e. a full download is needed.
        """
        if not self.pbf.exists():
            log.info("%s: no local PBF, a full download is needed", self.extract)
            return None
        if (state := self.pbf.replication_state()) is not None:
            log.info(
                "%s: local position %d, from the PBF header",
                self.extract,
                state.sequence,
            )
            return state
        if (state := self.state.load()) is not None:
            log.info(
                "%s: local position %d, from the state file",
                self.extract,
                state.sequence,
            )
            return state
        log.warning(
            "%s: PBF has no position in its header and there is no state file; "
            "a full download is needed",
            self.extract,
        )
        return None
