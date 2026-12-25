"""History tests: chains of bases and diffs, and restoring from them."""

import shutil
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest

from geosync import history, sync
from geosync.config import Config, HistoryConfig
from geosync.geofabrik import updater
from geosync.geofabrik.mirror import diff_path, local_states, state_path
from geosync.history import HistoryError, restore, rotate
from geosync.log import Logger, LogLevel
from geosync.state import Context, ReplicationState
from geosync.sync import Action
from tests.conftest import REMOTE, nodes, state_text
from tests.test_state import write_pbf

log = Logger(__name__, level=LogLevel.DEBUG)

CENTRO = "europe/italy/centro"
DAY_0 = datetime(2026, 1, 1, tzinfo=UTC)
FIRST = 100  # the sequence on day 0; one diff a day


# --- rotation: files only, one latest PBF and one diff per simulated day ----------


@pytest.fixture
def ctx(tmp_path: Path) -> Context:
    return Context(CENTRO, tmp_path)


def day(ctx: Context, n: int, keep_days: int | None, full: bool = False) -> None:
    """Day ``n``: the latest PBF is replaced, as an update does, then rotated."""
    sequence, stamp = FIRST + n, DAY_0 + timedelta(days=n)
    if n > 0 and not full:  # the diff applied today
        state = state_path(ctx.diffs_dir, sequence)
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(f"sequenceNumber={sequence}\ntimestamp={stamp.isoformat()}\n")
        diff_path(ctx.diffs_dir, sequence).write_text("diff")
    ctx.pbf.path.unlink(missing_ok=True)  # a new file, like os.replace
    write_pbf(ctx.pbf.path, sequence, f"{stamp:%Y-%m-%dT%H:%M:%SZ}")
    rotate(ctx, keep_days, full_download=full or n == 0)


def run_days(ctx: Context, days: int, keep_days: int | None) -> None:
    for n in range(days + 1):
        day(ctx, n, keep_days)


def test_first_base_is_a_hard_link(ctx: Context) -> None:
    day(ctx, 0, keep_days=30)
    assert ctx.bases() == [FIRST]
    assert ctx.base(FIRST).path.samefile(ctx.pbf.path)


def test_base_survives_the_update(ctx: Context) -> None:
    run_days(ctx, 1, keep_days=30)
    position = ctx.base(FIRST).replication_state()
    assert position is not None and position.sequence == FIRST
    assert not ctx.base(FIRST).path.samefile(ctx.pbf.path)


def test_enabling_history_makes_a_base(ctx: Context) -> None:
    ctx.pbf.path.parent.mkdir(exist_ok=True)
    write_pbf(ctx.pbf.path, FIRST, f"{DAY_0:%Y-%m-%dT%H:%M:%SZ}")
    rotate(ctx, keep_days=30, full_download=False)
    assert ctx.bases() == [FIRST]


@pytest.mark.parametrize(
    ("days", "bases", "first_diff"),
    [
        (29, [0], 1),
        (30, [0, 30], 1),  # a new chain; the previous one stays
        (59, [0, 30], 1),
        (60, [30, 60], 31),  # the oldest chain is deleted
        (65, [30, 60], 31),
    ],
)
def test_a_new_chain_every_keep_days_and_two_are_kept(
    ctx: Context, days: int, bases: list[int], first_diff: int
) -> None:
    run_days(ctx, days, keep_days=30)
    log.info("Day %d: bases %s", days, ctx.bases())
    assert ctx.bases() == [FIRST + b for b in bases]
    assert sorted(local_states(ctx.diffs_dir)) == list(
        range(FIRST + first_diff, FIRST + days + 1)
    )
    assert not diff_path(ctx.diffs_dir, FIRST + first_diff - 1).exists()


def test_skipped_days_count_by_the_data(ctx: Context) -> None:
    """Not by the number of runs: the first run 30 days after the base rotates."""
    day(ctx, 0, keep_days=30)
    day(ctx, 10, keep_days=30)
    assert ctx.bases() == [FIRST]
    day(ctx, 31, keep_days=30)
    assert ctx.bases() == [FIRST, FIRST + 31]


def test_full_download_starts_a_chain(ctx: Context) -> None:
    run_days(ctx, 5, keep_days=30)
    day(ctx, 6, keep_days=30, full=True)
    assert ctx.bases() == [FIRST, FIRST + 6]


def test_without_keep_days_nothing_is_deleted(ctx: Context) -> None:
    run_days(ctx, 65, keep_days=None)
    day(ctx, 66, keep_days=None, full=True)
    day(ctx, 67, keep_days=None, full=True)
    assert ctx.bases() == [FIRST, FIRST + 66, FIRST + 67]
    assert len(local_states(ctx.diffs_dir)) == 65


def test_no_latest_pbf_does_nothing(ctx: Context) -> None:
    rotate(ctx, keep_days=30, full_download=True)
    assert ctx.bases() == []


def test_copy_when_hard_links_fail(
    ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_links(source: Path, target: Path) -> None:
        raise OSError("hard links not supported")

    monkeypatch.setattr(history.os, "link", no_links)
    day(ctx, 0, keep_days=30)
    assert ctx.bases() == [FIRST]
    assert not ctx.base(FIRST).path.samefile(ctx.pbf.path)
    assert ctx.base(FIRST).path.read_bytes() == ctx.pbf.path.read_bytes()


# --- restore: real diffs from the replica, applied offline ------------------------


@pytest.fixture
def chain(replica: Path, tmp_path: Path) -> Config:
    """Base at 1 (node 1), diffs 2 to 5 on disk (diff N adds node N); no network."""
    config = Config(tmp_path / "data", (CENTRO,), history=HistoryConfig(True))
    ctx = Context(CENTRO, config.data_dir)
    ctx.pbf.path.parent.mkdir()
    write_pbf(ctx.pbf.path, 1, "2026-12-01T00:00:00Z")
    rotate(ctx, keep_days=None, full_download=True)
    start = ReplicationState.parse(state_text(1))
    updater.update_pbf(ctx, start, REMOTE, ctx.diffs_dir)
    shutil.rmtree(replica)  # restoring must not need the server
    return config


@pytest.mark.parametrize(
    ("at", "sequence"),
    [(3, 3), (5, 5), (1, 1), (date(2026, 12, 3), 3), (date(2026, 12, 31), 5)],
)
def test_restore(chain: Config, at: int | date, sequence: int) -> None:
    path = restore(chain, CENTRO, at)
    assert path.name == f"centro-rec-{sequence}.osm.pbf"
    assert nodes(path) == list(range(1, sequence + 1))
    position = Context(CENTRO, chain.data_dir).restored(sequence).replication_state()
    assert position == ReplicationState.parse(state_text(sequence))


def test_restore_keeps_the_latest_and_the_base(chain: Config) -> None:
    ctx = Context(CENTRO, chain.data_dir)
    restore(chain, CENTRO, 3)
    assert nodes(ctx.pbf.path) == [1, 2, 3, 4, 5]
    assert nodes(ctx.base(1).path) == [1]


@pytest.mark.parametrize(
    ("at", "message"),
    [
        (0, "no history base at or before 0"),
        (6, "diff 6 is not on disk"),
        (date(2026, 11, 30), "no version on disk as old as 2026-11-30"),
    ],
)
def test_restore_errors(chain: Config, at: int | date, message: str) -> None:
    with pytest.raises(HistoryError, match=message):
        restore(chain, CENTRO, at)


def test_restore_with_a_missing_diff(chain: Config) -> None:
    diff_path(Context(CENTRO, chain.data_dir).diffs_dir, 3).unlink()
    with pytest.raises(HistoryError, match="diff 3 is not on disk"):
        restore(chain, CENTRO, 4)


def test_restore_unknown_extract(chain: Config) -> None:
    with pytest.raises(HistoryError, match="not one of the configured extracts"):
        restore(chain, "europe/italy/sud", 3)


def test_restore_by_date_takes_the_whole_day(chain: Config) -> None:
    state = state_path(Context(CENTRO, chain.data_dir).diffs_dir, 3)
    state.write_text("sequenceNumber=3\ntimestamp=2026-12-03T18\\:30\\:00Z\n")
    assert restore(chain, CENTRO, date(2026, 12, 3)).name == "centro-rec-3.osm.pbf"


def test_enabling_history_keeps_the_first_diffs_restorable(
    replica: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The base is the PBF before the first diffs, so they can be used."""
    config = Config(tmp_path / "data", (CENTRO,), history=HistoryConfig(True))
    ctx = Context(CENTRO, config.data_dir)
    ctx.pbf.path.parent.mkdir()
    write_pbf(ctx.pbf.path, 1, "2026-12-01T00:00:00Z")
    monkeypatch.setattr(sync, "fetch_remote_state", lambda ctx: REMOTE)
    monkeypatch.setattr(
        "geosync.overpass.overpass.stop_overpass", lambda keep_served=False: False
    )

    [result] = sync.update(config)
    assert result.action is Action.APPLY_DIFFS
    assert result.position == REMOTE
    assert ctx.bases() == [1]
    assert nodes(restore(config, CENTRO, 3)) == [1, 2, 3]
