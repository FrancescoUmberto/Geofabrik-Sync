import dataclasses
import logging
from pathlib import Path
from typing import Any

import pytest

from geosync.config import (
    Config,
    ConfigError,
    HistoryConfig,
    OverpassConfig,
    RecoveryConfig,
)
from geosync.log import Logger, LogLevel
from geosync.state import BBox

log = Logger(__name__, level=LogLevel.DEBUG)

DATA_DIR = Path("/data")
TEMPLATE = Path(__file__).parent.parent / "configs" / "config.yaml"
MINIMAL = "data_dir: osm\nextracts: [europe/italy]\n"


def load(folder: Path, text: str) -> Config:
    """Write ``text`` to a YAML file in ``folder`` and load it."""
    path = folder / "test.yaml"
    path.write_text(text)
    log.info("YAML:\n%s", text)
    config = Config.load_config(path)
    log.info("Loaded: %r", config)
    return config


# --- Config and RecoveryConfig, created from Python ------------------------------


def test_defaults() -> None:
    config = Config(DATA_DIR, ("europe/italy",))
    assert config.recovery == RecoveryConfig(
        max_lag_days=30, full_download_on_corruption=True
    )


def test_data_dir_cannot_be_a_file(tmp_path: Path) -> None:
    pbf = tmp_path / "sud-261217.osm.pbf"
    pbf.touch()
    with pytest.raises(ConfigError, match="must be a folder"):
        Config(pbf, ("europe/italy/sud",))


def test_extracts_are_normalized_into_a_tuple() -> None:
    extracts: Any = ["/europe/italy/centro/", "europe/france"]
    config = Config(DATA_DIR, extracts)
    log.info("%r -> %r", extracts, config.extracts)
    assert config.extracts == ("europe/italy/centro", "europe/france")


@pytest.mark.parametrize(
    ("extracts", "message"),
    [
        ("europe/italy", "must be a list"),
        ([], "at least one"),
        ([1], "must be a string"),
        (["europe//italy"], "Invalid extract path"),
        (["<continent>/<country>"], "placeholder"),
        (["europe/italy", "/europe/italy/"], "duplicate extract"),
        (["europe/georgia", "north-america/us/georgia"], "same files"),
    ],
)
def test_invalid_extracts(extracts: Any, message: str) -> None:
    with pytest.raises(ConfigError, match=message) as error:
        Config(DATA_DIR, extracts)
    log.info("%r -> %s", extracts, error.value)


@pytest.mark.parametrize(
    "values",
    [
        {"max_lag_days": 0},
        {"max_lag_days": -5},
        {"max_lag_days": "30"},
        {"max_lag_days": True},  # a bool is an int in Python
        {"full_download_on_corruption": "no"},
    ],
)
def test_invalid_recovery(values: dict[str, Any]) -> None:
    with pytest.raises(ConfigError, match=next(iter(values))) as error:
        RecoveryConfig(**values)
    log.info("%r -> %s", values, error.value)


def test_replace_validates_again() -> None:
    config = Config(DATA_DIR, ("europe/italy",))
    with pytest.raises(ConfigError):
        dataclasses.replace(config, extracts=())


# --- Config.load_config ----------------------------------------------------------


def test_load_minimal_file_uses_defaults(tmp_path: Path) -> None:
    expected = Config((tmp_path / "osm").resolve(), ("europe/italy",))
    assert load(tmp_path, MINIMAL) == expected


def test_load_recovery_overrides_only_given_values(tmp_path: Path) -> None:
    config = load(tmp_path, MINIMAL + "recovery: {max_lag_days: 7}\n")
    assert config.recovery == RecoveryConfig(max_lag_days=7)


def test_load_empty_recovery_section(tmp_path: Path) -> None:
    assert load(tmp_path, MINIMAL + "recovery:\n").recovery == RecoveryConfig()


def test_data_dir_is_relative_to_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configs, elsewhere = tmp_path / "configs", tmp_path / "elsewhere"
    configs.mkdir()
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    config = load(configs, "data_dir: ../data/italy\nextracts: [europe/italy]\n")
    assert config.data_dir == (tmp_path / "data" / "italy").resolve()


def test_absolute_and_home_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = (tmp_path / "osm").resolve()
    monkeypatch.setenv("HOME", str(tmp_path))
    for data_dir in (str(target), "~/osm"):
        text = f"data_dir: {data_dir}\nextracts: [europe/italy]\n"
        assert load(tmp_path, text).data_dir == target


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "must contain a mapping"),
        ("- europe/italy\n", "must contain a mapping"),
        ("extracts: [1\n", "while parsing"),
        ("extracts: [europe/italy]\n", "missing required setting: data_dir"),
        ("data_dir: osm\n", "missing required setting: extracts"),
        ("data_dir: 5\nextracts: [europe/italy]\n", "data_dir must be a path"),
        (MINIMAL + "recovry: {}\n", "unknown setting: recovry"),
        (MINIMAL + "recovery: {max_lag_day: 7}\n", "unknown recovery setting"),
        (MINIMAL + "recovery: []\n", "recovery must be a mapping"),
        (MINIMAL + "recovery: {max_lag_days: -1}\n", "must be positive"),
    ],
)
def test_load_invalid_file(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message) as error:
        load(tmp_path, text)
    log.info("Raised as expected: %s", error.value)
    assert "test.yaml" in str(error.value)  # the message says which file is wrong


def test_load_missing_file(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        Config.load_config(tmp_path / "nope.yaml")


@pytest.mark.parametrize(("enabled", "warnings"), [("true", 1), ("false", 0)])
def test_planned_sections_warn_only_if_enabled(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, enabled: str, warnings: int
) -> None:
    # Explicit level, so GEOSYNC_LOG_LEVEL cannot hide the warning.
    caplog.set_level(logging.WARNING, logger="geosync.config")
    load(tmp_path, MINIMAL + f"update: {{enabled: {enabled}}}\n")
    messages = [r.message for r in caplog.records if r.levelno == logging.WARNING]
    assert len(messages) == warnings
    assert all("update" in message for message in messages)


# --- overpass --------------------------------------------------------------------

CENTRO = "europe/italy/centro"


@pytest.mark.parametrize(
    ("extract", "message"),
    [
        (None, "overpass.extract is required"),
        ("europe/italy/sud", "one of the extracts"),
    ],
)
def test_invalid_overpass(extract: str | None, message: str) -> None:
    with pytest.raises(ConfigError, match=message) as error:
        Config(DATA_DIR, (CENTRO,), overpass=OverpassConfig(True, extract))
    log.info("Raised as expected: %s", error.value)


def test_enabled_overpass_needs_the_extra(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("geosync.config.overpass_installed", lambda: False)
    with pytest.raises(ConfigError, match=r"geosync\[overpass\]"):
        OverpassConfig(enabled=True, extract=CENTRO)
    OverpassConfig(extract=CENTRO)  # disabled: fine without it


def test_only_the_overpass_extract_is_converted_to_bz2() -> None:
    overpass = OverpassConfig(enabled=True, extract="/europe/italy/centro/")
    config = Config(DATA_DIR, (CENTRO, "europe/italy/sud"), overpass=overpass)
    assert config.converts_to_bz2(CENTRO)
    assert not config.converts_to_bz2("europe/italy/sud")
    disabled = dataclasses.replace(config, overpass=OverpassConfig(extract=CENTRO))
    assert not disabled.converts_to_bz2(CENTRO)


def test_load_overpass_bbox(tmp_path: Path) -> None:
    text = MINIMAL + "overpass: {bbox: [14.15, 40.8, 14.35, 40.9]}\n"
    assert load(tmp_path, text).overpass.bbox == BBox(14.15, 40.8, 14.35, 40.9)


def test_load_overpass_section(tmp_path: Path) -> None:
    text = (
        "data_dir: osm\nextracts: [europe/italy/centro]\n"
        "overpass: {enabled: true, extract: europe/italy/centro,"
        " use_local_diffs: true}\n"
    )
    assert load(tmp_path, text).overpass == OverpassConfig(enabled=True, extract=CENTRO)


@pytest.mark.parametrize(
    ("section", "message"),
    [
        ("overpass: {enabled: yes please}", "must be true or false"),
        ("overpass: {convert_pbf: true}", "unknown overpass setting"),
        ("overpass: []", "overpass must be a mapping"),
        ("overpass: {bbox: [14, 40, 15]}", "must be \\[min_lon"),
        ("overpass: {bbox: [14, 40, 15, true]}", "must be \\[min_lon"),
        ("overpass: {bbox: 14 40 15 41}", "must be \\[min_lon"),
        ("overpass: {bbox: [15, 40, 14, 41]}", "Invalid bbox"),
    ],
)
def test_load_invalid_overpass_section(
    tmp_path: Path, section: str, message: str
) -> None:
    with pytest.raises(ConfigError, match=message):
        load(tmp_path, MINIMAL + section + "\n")


# --- configs/config.yaml, the template users copy --------------------------------


def test_template_must_be_filled_in() -> None:
    with pytest.raises(ConfigError, match="placeholder"):
        Config.load_config(TEMPLATE)


def test_filled_in_template_is_valid(tmp_path: Path) -> None:
    text = TEMPLATE.read_text()
    text = text.replace("<continent>/<country>", "europe/italy")
    text = text.replace("<region>", "italy")
    configs = tmp_path / "configs"
    configs.mkdir()
    config = load(configs, text)
    assert config.extracts == ("europe/italy",)
    assert config.data_dir == (tmp_path / "data" / "italy").resolve()


# --- history ---------------------------------------------------------------------


def test_load_history_section(tmp_path: Path) -> None:
    config = load(tmp_path, MINIMAL + "history: {enabled: true, keep_days: 30}\n")
    assert config.history == HistoryConfig(True, "diff_snapshots", 30)
    assert load(tmp_path, MINIMAL).history == HistoryConfig()


@pytest.mark.parametrize(
    ("section", "message"),
    [
        ("{mode: history_file}", "history_file is not implemented yet"),
        ("{mode: snapshots}", "history.mode must be diff_snapshots"),
        ("{keep_days: 0}", "positive integer"),
        ("{keep_days: true}", "positive integer"),
        ("{enabled: 1}", "true or false"),
        ("{keep: 3}", "unknown history setting: keep"),
    ],
)
def test_invalid_history(tmp_path: Path, section: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message) as error:
        load(tmp_path, MINIMAL + f"history: {section}\n")
    log.info("Raised as expected: %s", error.value)
