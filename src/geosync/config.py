"""
User settings, however they are provided: Python code, a YAML file or the CLI.

``Config`` holds the rules, so they apply to every source; ``Config.load_config()``
only deals with what is specific to a YAML file.
"""

from dataclasses import dataclass, field, fields
from importlib.util import find_spec
from pathlib import Path
from typing import Any

import yaml

from .log import Logger
from .shared import normalize_extract
from .state import BBox

log = Logger(__name__)

# Accepted in the YAML file but not read yet: their features are not implemented.
PLANNED_SECTIONS = frozenset({"update"})
PLANNED_OVERPASS_SETTINGS = frozenset({"use_local_diffs"})


class ConfigError(ValueError):
    """Raised when the configuration is invalid."""


def overpass_installed() -> bool:
    """Whether the ``overpass`` extra, which brings the Docker client, is installed."""
    return find_spec("docker") is not None


@dataclass(frozen=True)
class RecoveryConfig:
    """When to download the whole PBF again instead of applying diffs."""

    max_lag_days: int = 30
    full_download_on_corruption: bool = True

    def __post_init__(self) -> None:
        # bool is a subclass of int, so ``max_lag_days: true`` must be ruled out.
        if isinstance(self.max_lag_days, bool) or not isinstance(
            self.max_lag_days, int
        ):
            raise ConfigError(
                f"max_lag_days must be an integer, got {self.max_lag_days!r}"
            )
        if self.max_lag_days <= 0:
            raise ConfigError(f"max_lag_days must be positive, got {self.max_lag_days}")
        if not isinstance(self.full_download_on_corruption, bool):
            raise ConfigError(
                "full_download_on_corruption must be true or false, "
                f"got {self.full_download_on_corruption!r}"
            )


@dataclass(frozen=True)
class OverpassConfig:
    """
    The Overpass instance. When enabled, its extract is also kept as a BZ2 file,
    the format Overpass imports.
    """

    enabled: bool = False
    extract: str | None = None
    image: str = "wiktorn/overpass-api"
    port: int = 12345  # on the host, for http://localhost:<port>/api/interpreter
    bbox: BBox | None = None  # a list of 4 numbers is accepted too

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ConfigError(
                f"overpass.enabled must be true or false, got {self.enabled!r}"
            )
        if self.enabled and not self.extract:
            raise ConfigError("overpass.extract is required when Overpass is enabled")
        if self.enabled and not overpass_installed():
            raise ConfigError(
                "Overpass needs the overpass extra: pip install 'geosync[overpass]'"
            )
        port_ok = isinstance(self.port, int) and not isinstance(self.port, bool)
        if not (port_ok and 0 < self.port < 65536):
            raise ConfigError(f"overpass.port must be a TCP port, got {self.port!r}")
        if self.bbox is not None and not isinstance(self.bbox, BBox):
            object.__setattr__(self, "bbox", _bbox(self.bbox))


@dataclass(frozen=True)
class HistoryConfig:
    """
    Keep past versions of every extract restorable (see ``geosync.history``): a base
    PBF and the diffs applied after it.

    :param keep_days: Every ``keep_days`` a new base starts a new chain, and the
        chain before the previous one is deleted: the last ``keep_days`` days are
        always restorable. None keeps everything.
    """

    enabled: bool = False
    mode: str = "diff_snapshots"
    keep_days: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ConfigError(
                f"history.enabled must be true or false, got {self.enabled!r}"
            )
        if self.mode == "history_file":
            raise ConfigError("history.mode history_file is not implemented yet")
        if self.mode != "diff_snapshots":
            raise ConfigError(f"history.mode must be diff_snapshots, got {self.mode!r}")
        if self.keep_days is not None and (
            isinstance(self.keep_days, bool)
            or not isinstance(self.keep_days, int)
            or self.keep_days < 1
        ):
            raise ConfigError(
                f"history.keep_days must be a positive integer, got {self.keep_days!r}"
            )


@dataclass(frozen=True)
class Config:
    """
    Valid settings: if a ``Config`` exists, the rest of the code can trust it.

    :param data_dir: Folder holding the files of all the extracts; each PBF is
        named ``{zone}-latest.osm.pbf``. It is created if missing.
    :param extracts: Geofabrik paths, e.g. ``europe/italy/centro``. They are
        normalized, and stored as a tuple whatever sequence is given.
    :raises ConfigError: if a value is invalid.
    """

    data_dir: Path
    extracts: tuple[str, ...]
    recovery: RecoveryConfig = field(default_factory=RecoveryConfig)
    overpass: OverpassConfig = field(default_factory=OverpassConfig)
    history: HistoryConfig = field(default_factory=HistoryConfig)

    def __post_init__(self) -> None:
        if self.data_dir.exists() and not self.data_dir.is_dir():
            raise ConfigError(f"data_dir must be a folder, not a file: {self.data_dir}")
        # The class is frozen, so this is the way to replace a field here.
        object.__setattr__(self, "extracts", _validate_extracts(self.extracts))
        overpass = self.overpass
        if (
            overpass.enabled
            and normalize_extract(overpass.extract or "") not in self.extracts
        ):
            raise ConfigError(
                f"overpass.extract must be one of the extracts, got {overpass.extract}"
            )

    def converts_to_bz2(self, extract: str) -> bool:
        """Whether ``extract`` is also kept as BZ2: only the one Overpass loads."""
        overpass = self.overpass
        return overpass.enabled and normalize_extract(overpass.extract or "") == extract

    @classmethod
    def load_config(cls, path: Path | str) -> "Config":
        """
        Load the configuration from a YAML file.

        A relative ``data_dir`` is resolved against the folder of the file.

        :raises ConfigError: if the file is malformed or a value is invalid.
        :raises FileNotFoundError: if the file does not exist.
        """
        path = Path(path)
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8"))
            return cls._from_yaml(data, path.parent)
        except (yaml.YAMLError, ConfigError) as e:
            raise ConfigError(f"{path}: {e}") from e

    @classmethod
    def _from_yaml(cls, data: Any, base_dir: Path) -> "Config":
        if not isinstance(data, dict):
            raise ConfigError("the file must contain a mapping of settings")
        _reject_unknown_keys(data, _field_names(cls) | PLANNED_SECTIONS, "setting")

        for key in ("data_dir", "extracts"):
            if data.get(key) is None:
                raise ConfigError(f"missing required setting: {key}")
        if not isinstance(data["data_dir"], str):
            raise ConfigError(f"data_dir must be a path, got {data['data_dir']!r}")

        recovery = _section(data, "recovery", _field_names(RecoveryConfig))
        history = _section(data, "history", _field_names(HistoryConfig))
        overpass = _section(
            data, "overpass", _field_names(OverpassConfig) | PLANNED_OVERPASS_SETTINGS
        )

        for name in sorted(PLANNED_SECTIONS):
            section = data.get(name)
            if isinstance(section, dict) and section.get("enabled"):
                log.warning("%s is enabled but not implemented yet: ignored", name)

        return cls(
            data_dir=(base_dir / Path(data["data_dir"]).expanduser()).resolve(),
            extracts=data["extracts"],
            recovery=RecoveryConfig(**recovery),
            overpass=OverpassConfig(
                **{
                    k: v
                    for k, v in overpass.items()
                    if k not in PLANNED_OVERPASS_SETTINGS
                }
            ),
            history=HistoryConfig(**history),
        )


def _validate_extracts(extracts: Any) -> tuple[str, ...]:
    """Normalize the extracts and check that they can live in the same folder."""
    # A string is a sequence too: it would be read as one extract per letter.
    if not isinstance(extracts, (list, tuple)):
        raise ConfigError(f"extracts must be a list of paths, got {extracts!r}")
    if not extracts:
        raise ConfigError("at least one extract is required")

    zones: dict[str, str] = {}
    for raw in extracts:
        if not isinstance(raw, str):
            raise ConfigError(f"an extract must be a string, got {raw!r}")
        if "<" in raw or ">" in raw:
            raise ConfigError(f"replace the placeholder {raw!r} with a real extract")
        try:
            extract = normalize_extract(raw)
        except ValueError as e:
            raise ConfigError(str(e)) from e
        # Files are named after the zone, so equal zones would overwrite each other.
        zone = extract.split("/")[-1]
        if zones.get(zone) == extract:
            raise ConfigError(f"duplicate extract: {extract}")
        if zone in zones:
            raise ConfigError(
                f"{zones[zone]} and {extract} would use the same files ({zone}-*)"
            )
        zones[zone] = extract
    return tuple(zones.values())


def _bbox(value: Any) -> BBox:
    numbers = isinstance(value, (list, tuple)) and all(
        isinstance(v, (int, float)) and not isinstance(v, bool) for v in value
    )
    if not numbers or len(value) != 4:
        raise ConfigError(
            f"overpass.bbox must be [min_lon, min_lat, max_lon, max_lat], got {value!r}"
        )
    try:
        return BBox(*map(float, value))
    except ValueError as e:
        raise ConfigError(str(e)) from e


def _section(data: dict[Any, Any], name: str, known: frozenset[str]) -> dict[str, Any]:
    """The settings of section ``name``; an empty or missing one means the defaults."""
    section = data.get(name)
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise ConfigError(f"{name} must be a mapping, got {section!r}")
    _reject_unknown_keys(section, known, f"{name} setting")
    return section


def _field_names(cls: type) -> frozenset[str]:
    return frozenset(f.name for f in fields(cls))


def _reject_unknown_keys(
    data: dict[Any, Any], known: frozenset[str], what: str
) -> None:
    if unknown := sorted(str(key) for key in data.keys() - known):
        raise ConfigError(
            f"unknown {what}: {', '.join(unknown)} (known: {', '.join(sorted(known))})"
        )
