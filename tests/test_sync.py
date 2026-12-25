"""Orchestrator tests. Download and diffs are fakes: they have their own tests."""

import logging
import os
import time
from datetime import timedelta
from pathlib import Path

import pytest
import requests

from geosync import sync
from geosync.config import Config, HistoryConfig, OverpassConfig, RecoveryConfig
from geosync.geofabrik.updater import UpdateError
from geosync.log import Logger, LogLevel
from geosync.overpass import overpass
from geosync.state import BZ2, BBox, Context, ReplicationState
from geosync.sync import Action, Result
from tests.test_state import POSITION, write_pbf

log = Logger(__name__, level=LogLevel.DEBUG)

CENTRO, SUD = "europe/italy/centro", "europe/italy/sud"
NO_RECOVERY = RecoveryConfig(full_download_on_corruption=False)


def position(offset: int) -> ReplicationState:
    """``offset`` diffs, one per day, after the remote position ``POSITION``."""
    return ReplicationState(
        POSITION.sequence + offset, POSITION.timestamp + timedelta(days=offset)
    )


class FakeGeofabrik:
    """Stands in for the downloader, the updater and Overpass; records their use."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.remote = POSITION
        self.unreachable: set[str] = set()
        self.update_error: Exception | None = None
        self.overpass_error: Exception | None = None
        self.overpass_outdated = False  # what needs_rebuild() answers
        self.overpass_stops = 0
        self.diffs_dirs: list[Path | None] = []  # where update_pbf kept the diffs

    def fetch_remote_state(self, ctx: Context) -> ReplicationState:
        if ctx.extract in self.unreachable:
            raise requests.ConnectionError("unreachable")
        return self.remote

    def download_pbf_file(self, ctx: Context) -> Path:
        self.calls.append(f"download {ctx.zone}")
        self._write(ctx)
        return ctx.pbf.path

    def update_pbf(
        self,
        ctx: Context,
        local: ReplicationState,
        remote: ReplicationState,
        diffs_dir: Path | None = None,
    ) -> ReplicationState:
        self.calls.append(f"diffs {ctx.zone} {local.sequence}-{remote.sequence}")
        self.diffs_dirs.append(diffs_dir)
        if self.update_error:
            raise self.update_error
        self._write(ctx)
        return remote

    def update_overpass(self, bz2: BZ2, config: OverpassConfig) -> bool:
        zone = bz2.path.name.split("-")[0]
        self.calls.append(f"overpass {zone} from {bz2.path.name}")
        if self.overpass_error:
            raise self.overpass_error
        return True

    def needs_rebuild(self, bz2: BZ2) -> bool:
        return self.overpass_outdated

    def stop_overpass(self, keep_served: bool = False) -> bool:
        assert keep_served  # update never stops an instance of geosync serve
        self.overpass_stops += 1
        return True

    def _write(self, ctx: Context) -> None:
        ctx.pbf.path.unlink(missing_ok=True)
        write_pbf(ctx.pbf.path, self.remote.sequence)


@pytest.fixture
def geofabrik(monkeypatch: pytest.MonkeyPatch) -> FakeGeofabrik:
    fake = FakeGeofabrik()
    for name in ("fetch_remote_state", "download_pbf_file", "update_pbf"):
        monkeypatch.setattr(sync, name, getattr(fake, name))
    for name in ("update_overpass", "needs_rebuild", "stop_overpass"):
        monkeypatch.setattr(overpass, name, getattr(fake, name))
    return fake


def local_pbf(folder: Path, sequence: int) -> Path:
    path = Context(CENTRO, folder).pbf.path
    write_pbf(path, sequence)
    return path


def update_one(folder: Path, recovery: RecoveryConfig | None = None) -> Result:
    [result] = sync.update(Config(folder, (CENTRO,), recovery or RecoveryConfig()))
    log.info("Result: %r", result)
    return result


# --- decide ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("local", "expected"),
    [
        (None, Action.FULL_DOWNLOAD),
        (position(0), Action.UP_TO_DATE),
        (position(1), Action.UP_TO_DATE),  # the PBF was published before state.txt
        (position(-1), Action.APPLY_DIFFS),
        (position(-30), Action.APPLY_DIFFS),  # exactly max_lag_days
        (position(-31), Action.FULL_DOWNLOAD),
    ],
)
def test_decide(local: ReplicationState | None, expected: Action) -> None:
    assert sync.decide(local, POSITION, max_lag_days=30) is expected


# --- update ----------------------------------------------------------------------


def test_first_run_downloads(geofabrik: FakeGeofabrik, tmp_path: Path) -> None:
    assert update_one(tmp_path) == Result(CENTRO, Action.FULL_DOWNLOAD, POSITION)
    assert geofabrik.calls == ["download centro"]


def test_behind_applies_diffs(geofabrik: FakeGeofabrik, tmp_path: Path) -> None:
    local_pbf(tmp_path, 4060)
    assert update_one(tmp_path) == Result(CENTRO, Action.APPLY_DIFFS, POSITION)
    assert geofabrik.calls == ["diffs centro 4060-4062"]


def test_up_to_date_does_nothing(geofabrik: FakeGeofabrik, tmp_path: Path) -> None:
    local_pbf(tmp_path, 4062)
    assert update_one(tmp_path) == Result(CENTRO, Action.UP_TO_DATE, POSITION)
    assert geofabrik.calls == []


def test_one_failure_does_not_stop_the_others(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    geofabrik.unreachable = {CENTRO}
    centro, sud = sync.update(Config(tmp_path, (CENTRO, SUD)))
    assert isinstance(centro.error, requests.ConnectionError)
    assert sud == Result(SUD, Action.FULL_DOWNLOAD, POSITION)


# --- recovery --------------------------------------------------------------------


def test_corrupt_pbf(geofabrik: FakeGeofabrik, tmp_path: Path) -> None:
    pbf = Context(CENTRO, tmp_path).pbf.path
    pbf.write_bytes(b"garbage")

    assert isinstance(update_one(tmp_path, NO_RECOVERY).error, RuntimeError)
    assert geofabrik.calls == []
    assert pbf.read_bytes() == b"garbage"

    assert update_one(tmp_path) == Result(CENTRO, Action.FULL_DOWNLOAD, POSITION)
    assert geofabrik.calls == ["download centro"]


def test_corruption_found_while_applying_diffs(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    local_pbf(tmp_path, 4061)
    geofabrik.update_error = RuntimeError("PBF error")

    assert update_one(tmp_path, NO_RECOVERY).error is geofabrik.update_error
    assert "download centro" not in geofabrik.calls

    assert update_one(tmp_path) == Result(CENTRO, Action.FULL_DOWNLOAD, POSITION)
    assert geofabrik.calls[-1] == "download centro"


@pytest.mark.parametrize(
    ("behind", "downloads"), [(1, False), (2, False), (3, True), (4, True)]
)
def test_missing_diff_waits_until_the_third(
    geofabrik: FakeGeofabrik, tmp_path: Path, behind: int, downloads: bool
) -> None:
    local_pbf(tmp_path, POSITION.sequence - behind)
    geofabrik.update_error = requests.HTTPError("404")
    # The corruption option is off: a missing diff does not depend on it.
    result = update_one(tmp_path, NO_RECOVERY)
    if downloads:
        assert result == Result(CENTRO, Action.FULL_DOWNLOAD, POSITION)
    else:
        assert result.error is geofabrik.update_error
    assert ("download centro" in geofabrik.calls) is downloads


def test_other_update_errors_never_download(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    local_pbf(tmp_path, 4050)
    geofabrik.update_error = UpdateError("network down")
    assert update_one(tmp_path).error is geofabrik.update_error
    assert "download centro" not in geofabrik.calls


# --- check -----------------------------------------------------------------------


def test_check_reports_without_changing_anything(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    pbf = local_pbf(tmp_path, 4060)
    before = pbf.read_bytes()
    centro, sud = sync.check(Config(tmp_path, (CENTRO, SUD)))
    assert centro.action is Action.APPLY_DIFFS
    assert centro.position is not None and centro.position.sequence == 4060
    assert sud == Result(SUD, Action.FULL_DOWNLOAD)
    assert geofabrik.calls == []
    assert pbf.read_bytes() == before
    assert list(tmp_path.iterdir()) == [pbf]


# --- BZ2 for Overpass ------------------------------------------------------------

OVERPASS = OverpassConfig(enabled=True, extract=CENTRO)


def run_with_overpass(folder: Path, dry_run: bool = False) -> list[Result]:
    config = Config(folder, (CENTRO, SUD), overpass=OVERPASS)
    results = sync.check(config) if dry_run else sync.update(config)
    log.info("Results: %r", results)
    return results


def hours_ago(path: Path, hours: int) -> int:
    """Set the modification time of ``path`` to ``hours`` ago; return it."""
    mtime = time.time_ns() - hours * 3600 * 10**9
    os.utime(path, ns=(mtime, mtime))
    return mtime


def test_bz2_is_converted_only_for_the_overpass_extract(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    run_with_overpass(tmp_path)
    assert sorted(p.name for p in tmp_path.glob("*.bz2")) == ["centro-latest.osm.bz2"]


@pytest.mark.parametrize("pbf_offset", [-1, 0])  # behind (diffs) or up to date
def test_bz2_follows_the_pbf(
    geofabrik: FakeGeofabrik, tmp_path: Path, pbf_offset: int
) -> None:
    ctx = Context(CENTRO, tmp_path)
    write_pbf(ctx.pbf.path, POSITION.sequence + pbf_offset)
    ctx.bz2.convert_from(ctx.pbf)
    hours_ago(ctx.pbf.path, 2)
    converted_at = hours_ago(ctx.bz2.path, 1)  # converted after the PBF
    run_with_overpass(tmp_path)
    reconverted = ctx.bz2.path.stat().st_mtime_ns != converted_at
    assert reconverted == (pbf_offset < 0)


def test_missing_or_older_bz2_is_converted_even_if_the_pbf_is_up_to_date(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    ctx = Context(CENTRO, tmp_path)
    write_pbf(ctx.pbf.path, POSITION.sequence)
    run_with_overpass(tmp_path)  # missing, e.g. Overpass just enabled
    assert ctx.bz2.exists()

    hours_ago(ctx.bz2.path, 1)  # e.g. the PBF changed, then the conversion failed
    run_with_overpass(tmp_path)
    assert not ctx.bz2.outdated(ctx.pbf)
    assert geofabrik.calls == [  # the Centro PBF is never touched
        "overpass centro from centro-latest.osm.bz2",
        "download sud",
        "overpass centro from centro-latest.osm.bz2",
    ]


def test_failed_conversion_fails_the_extract_but_keeps_the_pbf(
    geofabrik: FakeGeofabrik, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disk_full(self: object, pbf: object) -> None:
        raise OSError("No space left on device")

    monkeypatch.setattr("geosync.state.BZ2.convert_from", disk_full)
    centro, sud = run_with_overpass(tmp_path)
    assert isinstance(centro.error, OSError)
    assert sud.error is None
    assert Context(CENTRO, tmp_path).local_state() == POSITION


def test_bbox_applies_only_to_the_overpass_extract(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    bbox = BBox(12.0, 41.0, 13.0, 42.0)
    overpass = OverpassConfig(enabled=True, extract=CENTRO, bbox=bbox)
    sync.update(Config(tmp_path, (CENTRO, SUD), overpass=overpass))
    assert [p.name for p in tmp_path.glob("*.bz2")] == [
        "centro-latest_12_41_13_42.osm.bz2"
    ]


def test_check_does_not_convert(geofabrik: FakeGeofabrik, tmp_path: Path) -> None:
    write_pbf(Context(CENTRO, tmp_path).pbf.path, POSITION.sequence)
    run_with_overpass(tmp_path, dry_run=True)
    assert list(tmp_path.glob("*.bz2")) == []


# --- Overpass --------------------------------------------------------------------


def test_overpass_runs_after_the_conversion_only_for_its_extract(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    run_with_overpass(tmp_path)
    assert geofabrik.calls == [
        "download centro",
        "overpass centro from centro-latest.osm.bz2",
        "download sud",
    ]


def test_failed_overpass_fails_its_extract_only(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    geofabrik.overpass_error = RuntimeError("Overpass build failed")
    centro, sud = run_with_overpass(tmp_path)
    assert isinstance(centro.error, RuntimeError)
    assert sud.error is None
    assert Context(CENTRO, tmp_path).bz2.exists()  # converted before the failure


@pytest.mark.parametrize("outdated", [True, False])
def test_check_reports_an_overpass_rebuild(
    geofabrik: FakeGeofabrik,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    outdated: bool,
) -> None:
    ctx = Context(CENTRO, tmp_path)
    write_pbf(ctx.pbf.path, POSITION.sequence)
    ctx.bz2.convert_from(ctx.pbf)
    geofabrik.overpass_outdated = outdated
    caplog.set_level(logging.INFO, logger="geosync.sync")
    run_with_overpass(tmp_path, dry_run=True)
    assert ("would rebuild Overpass" in caplog.text) == outdated
    assert not any(call.startswith("overpass") for call in geofabrik.calls)


@pytest.mark.parametrize("enabled", [True, False])
def test_update_stops_overpass_only_if_disabled(
    geofabrik: FakeGeofabrik, tmp_path: Path, enabled: bool
) -> None:
    settings = OverpassConfig(enabled=enabled, extract=CENTRO)
    sync.update(Config(tmp_path, (CENTRO,), overpass=settings))
    assert geofabrik.overpass_stops == (0 if enabled else 1)


def test_update_without_the_overpass_extra(
    geofabrik: FakeGeofabrik, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sync, "overpass_installed", lambda: False)
    [result] = sync.update(Config(tmp_path, (CENTRO,)))
    assert result.error is None
    assert geofabrik.overpass_stops == 0


def test_check_never_stops_overpass(geofabrik: FakeGeofabrik, tmp_path: Path) -> None:
    sync.check(Config(tmp_path, (CENTRO,)))
    assert geofabrik.overpass_stops == 0


# --- history ---------------------------------------------------------------------

HISTORY = HistoryConfig(enabled=True, keep_days=30)


@pytest.mark.parametrize("enabled", [True, False])
def test_history_keeps_the_diffs_and_a_base(
    geofabrik: FakeGeofabrik, tmp_path: Path, enabled: bool
) -> None:
    local_pbf(tmp_path, 4060)
    history = HistoryConfig(enabled=enabled)
    [result] = sync.update(Config(tmp_path, (CENTRO,), history=history))
    assert result == Result(CENTRO, Action.APPLY_DIFFS, POSITION)
    ctx = Context(CENTRO, tmp_path)
    assert geofabrik.diffs_dirs == [ctx.diffs_dir if enabled else None]
    assert ctx.bases() == ([4060] if enabled else [])  # the PBF before the diffs


def test_history_enabled_on_an_up_to_date_pbf(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    local_pbf(tmp_path, 4062)
    sync.update(Config(tmp_path, (CENTRO,), history=HISTORY))
    assert Context(CENTRO, tmp_path).bases() == [4062]


def test_corruption_while_applying_diffs_starts_a_chain(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    local_pbf(tmp_path, 4060)
    geofabrik.update_error = RuntimeError("corrupt")
    [result] = sync.update(Config(tmp_path, (CENTRO,), history=HISTORY))
    assert result.action is Action.FULL_DOWNLOAD
    assert Context(CENTRO, tmp_path).bases() == [4060, 4062]


def test_full_download_starts_a_history_chain(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    config = Config(tmp_path, (CENTRO,), history=HISTORY)
    sync.update(config)  # nothing local
    geofabrik.remote = position(40)  # too far behind: downloaded again
    sync.update(config)
    assert geofabrik.calls == ["download centro", "download centro"]
    assert Context(CENTRO, tmp_path).bases() == [4062, 4102]


def test_check_never_touches_the_history(
    geofabrik: FakeGeofabrik, tmp_path: Path
) -> None:
    local_pbf(tmp_path, 4060)
    sync.check(Config(tmp_path, (CENTRO,), history=HISTORY))
    assert Context(CENTRO, tmp_path).bases() == []
