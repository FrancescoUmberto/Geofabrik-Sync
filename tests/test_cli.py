"""CLI tests. ``check`` and ``update`` are fakes here: they have their own tests."""

import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
import requests

from geofabrik_sync import cli
from geofabrik_sync.config import Config
from geofabrik_sync.log import Logger, LogLevel
from geofabrik_sync.state import ReplicationState
from geofabrik_sync.sync import Action, Result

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
    """Run ``geofabrik-sync`` with ``args``; return its exit code."""
    monkeypatch.setattr(sys, "argv", ["geofabrik-sync", *args])
    try:
        code = cli.main()
    except SystemExit as e:  # raised by argparse
        code = int(e.code or 0)
    log.info("geofabrik-sync %s -> exit %d", " ".join(args), code)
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
    monkeypatch.chdir(tmp_path)
    assert run(monkeypatch, *args) == 2
    err = capsys.readouterr().err
    log.info("stderr:\n%s", err)
    assert message in err
    assert "Traceback" not in err
    assert commands.calls == []
