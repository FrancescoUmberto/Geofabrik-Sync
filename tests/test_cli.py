"""CLI tests. ``check`` and ``update`` are fakes here: they have their own tests."""

import sys
from collections.abc import Callable
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
import requests

from geosync import cli
from geosync.config import Config
from geosync.history import HistoryError
from geosync.log import Logger, LogLevel
from geosync.state import ReplicationState
from geosync.sync import Action, Result

log = Logger(__name__, level=LogLevel.DEBUG)

POSITION = ReplicationState(4065, datetime(2026, 12, 20, 21, 21, 20, tzinfo=UTC))
OK = Result("europe/italy/centro", Action.APPLY_DIFFS, POSITION)
NEW = Result("europe/italy/sud", Action.FULL_DOWNLOAD)
FAILED = Result("europe/italy/isole", error=requests.HTTPError("404 Not Found"))


class FakeCommands:
    """Replace ``check`` and ``update`` everywhere in the CLI: no network, no files."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.results = [OK]
        self.calls: list[tuple[str, Config]] = []
        fakes = {name: self._fake(name) for name in ("check", "update")}
        monkeypatch.setattr(cli, "COMMANDS", fakes)
        for name, fake in fakes.items():
            monkeypatch.setattr(cli, name, fake)

    def _fake(self, name: str) -> Callable[[Config], list[Result]]:
        def command(config: Config) -> list[Result]:
            self.calls.append((name, config))
            return self.results

        return command


@pytest.fixture
def commands(monkeypatch: pytest.MonkeyPatch) -> FakeCommands:
    return FakeCommands(monkeypatch)


@pytest.fixture
def config_file(tmp_path: Path) -> Path:
    path = tmp_path / "test.yaml"
    path.write_text("data_dir: osm\nextracts: [europe/italy/centro]\n")
    return path


def run(monkeypatch: pytest.MonkeyPatch, *args: str) -> int:
    """Run ``geosync`` with ``args``; return its exit code."""
    monkeypatch.setattr(sys, "argv", ["geosync", *args])
    try:
        code = cli.main()
    except SystemExit as e:  # raised by argparse
        code = int(e.code or 0)
    log.info("geosync %s -> exit %d", " ".join(args), code)
    return code


@pytest.mark.parametrize("command", ["check", "update"])
def test_runs_the_command_with_the_loaded_config(
    monkeypatch: pytest.MonkeyPatch,
    commands: FakeCommands,
    config_file: Path,
    command: str,
) -> None:
    assert run(monkeypatch, command, "--config", str(config_file)) == 0
    assert commands.calls == [(command, Config.load_config(config_file))]


def test_prints_one_line_per_extract(
    monkeypatch: pytest.MonkeyPatch,
    commands: FakeCommands,
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    commands.results = [OK, NEW, FAILED]
    code = run(monkeypatch, "update", "--config", str(config_file))
    out = capsys.readouterr().out
    log.info("stdout:\n%s", out)
    assert out.splitlines() == [
        "europe/italy/centro: apply diffs (local sequence: 4065)",
        "europe/italy/sud: full download (local sequence: none)",
        "europe/italy/isole: failed (404 Not Found)",
    ]
    assert code == 1


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["update"], "required: --config"),
        (["sync", "--config", "x.yaml"], "invalid choice"),
        (["update", "--config", "missing.yaml"], "No such file"),
        (["update", "--config", "."], "Is a directory"),
        (["update", "--config", "invalid.yaml"], "at least one extract"),
        (["restore", "--config", "x.yaml", "--extract", "e"], "--sequence --date"),
        (
            ["restore", "--config", "two.yaml", "--sequence", "1"],
            "--extract is required: europe/italy/centro, europe/italy/sud",
        ),
        (
            ["restore", "--config", "x.yaml", "--extract", "e", "--sequence", "1"]
            + ["--date", "2026-11-01"],
            "not allowed with",
        ),
        (
            ["restore", "--config", "x.yaml", "--extract", "e", "--date", "1 Nov"],
            "invalid fromisoformat value",
        ),
    ],
)
def test_invalid_arguments_or_config_exit_with_2(
    monkeypatch: pytest.MonkeyPatch,
    commands: FakeCommands,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    message: str,
) -> None:
    (tmp_path / "invalid.yaml").write_text("data_dir: osm\nextracts: []\n")
    (tmp_path / "two.yaml").write_text(
        "data_dir: osm\nextracts: [europe/italy/centro, europe/italy/sud]\n"
    )
    monkeypatch.chdir(tmp_path)
    assert run(monkeypatch, *args) == 2
    err = capsys.readouterr().err
    log.info("stderr:\n%s", err)
    assert message in err
    assert "Traceback" not in err
    assert commands.calls == []


# --- restore ---------------------------------------------------------------------

RESTORED = Path("/data/centro-rec-4065.osm.pbf")


@pytest.mark.parametrize(
    ("args", "at"),
    [(["--sequence", "4065"], 4065), (["--date", "2026-11-01"], date(2026, 11, 1))],
)
def test_restore(
    monkeypatch: pytest.MonkeyPatch,
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
    args: list[str],
    at: int | date,
) -> None:
    calls = []

    def restore(config: Config, extract: str, when: int | date) -> Path:
        calls.append((config, extract, when))
        return RESTORED

    monkeypatch.setattr(cli, "restore", restore)
    code = run(
        monkeypatch,
        "restore",
        "--config",
        str(config_file),
        "--extract",
        OK.extract,
        *args,
    )
    assert code == 0
    assert calls == [(Config.load_config(config_file), OK.extract, at)]
    assert capsys.readouterr().out == f"{OK.extract}: restored to {RESTORED}\n"


def test_restore_failure_exits_with_1(
    monkeypatch: pytest.MonkeyPatch,
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def restore(config: Config, extract: str, when: int | date) -> Path:
        raise HistoryError("diff 3 is not on disk")

    monkeypatch.setattr(cli, "restore", restore)
    args = ["--config", str(config_file), "--extract", OK.extract, "--sequence", "4"]
    assert run(monkeypatch, "restore", *args) == 1
    out = capsys.readouterr().out
    assert out == f"{OK.extract}: failed (diff 3 is not on disk)\n"


def test_restore_the_only_extract_without_naming_it(
    monkeypatch: pytest.MonkeyPatch,
    config_file: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = []

    def restore(config: Config, extract: str, when: int | date) -> Path:
        calls.append(extract)
        return RESTORED

    monkeypatch.setattr(cli, "restore", restore)
    args = ["--config", str(config_file), "--date", "2026-12-17"]
    assert run(monkeypatch, "restore", *args) == 0
    assert calls == [OK.extract]  # the only extract in config_file
    assert capsys.readouterr().out == f"{OK.extract}: restored to {RESTORED}\n"
