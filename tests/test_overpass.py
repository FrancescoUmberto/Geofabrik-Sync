"""Overpass tests. Docker is a fake: no container is started."""

from pathlib import Path
from typing import Any

import pytest
from docker.errors import DockerException, NotFound

from geosync.config import OverpassConfig
from geosync.log import Logger, LogLevel
from geosync.overpass import overpass
from geosync.overpass.overpass import CONTAINER, SOURCE_LABEL, VOLUME
from geosync.state import BZ2, PBF, Context
from tests.test_state import write_pbf

log = Logger(__name__, level=LogLevel.DEBUG)

CONFIG = OverpassConfig(enabled=True, extract="europe/italy/centro", port=8080)


class FakeContainer:
    def __init__(self, docker: "FakeDocker", name: str, **options: Any) -> None:
        self.docker, self.name, self.options = docker, name, options
        self.labels: dict[str, str] = options.get("labels", {})
        self.status = "running"

    def wait(self, timeout: int) -> dict[str, int]:
        return {"StatusCode": self.docker.init_exit_code}

    def logs(self, tail: int) -> bytes:
        return b"bzip2 error: read failed"

    def stop(self, timeout: int) -> None:
        self.docker.events.append(f"stop {self.name}")
        self.status = "exited"

    def start(self) -> None:
        self.docker.events.append(f"start {self.name}")
        self.status = "running"

    def remove(self, force: bool) -> None:
        self.docker.events.append(f"remove {self.name}")
        del self.docker.containers_by_name[self.name]


class FakeDocker:
    """The parts of ``docker.DockerClient`` the module uses."""

    def __init__(self) -> None:
        self.containers_by_name: dict[str, FakeContainer] = {}
        self.events: list[str] = []
        self.volume_exists = True
        self.init_exit_code = 0
        self.containers, self.volumes = self, self  # client.containers.get(...)

    # client.containers
    def get(self, name: str) -> Any:
        if name == VOLUME:  # client.volumes.get(...)
            if not self.volume_exists:
                raise NotFound("no volume")
            return self
        if name not in self.containers_by_name:
            raise NotFound("no container")
        return self.containers_by_name[name]

    def run(self, image: str, name: str, **options: Any) -> FakeContainer:
        self.events.append(f"run {name}")
        self.volume_exists = True  # Docker creates a mounted volume if missing
        container = FakeContainer(self, name, image=image, **options)
        self.containers_by_name[name] = container
        return container

    # client.volumes.get(VOLUME).remove(...)
    def remove(self, force: bool) -> None:
        self.events.append("remove volume")
        self.volume_exists = False


@pytest.fixture
def docker(monkeypatch: pytest.MonkeyPatch) -> FakeDocker:
    fake = FakeDocker()
    monkeypatch.setattr("docker.from_env", lambda: fake)
    return fake


@pytest.fixture
def ctx(tmp_path: Path) -> Context:
    ctx = Context("europe/italy/centro", tmp_path)
    write_pbf(ctx.pbf.path, 4062)
    ctx.bz2.convert_from(ctx.pbf)
    return ctx


def test_first_run_builds_then_serves(docker: FakeDocker, ctx: Context) -> None:
    assert overpass.needs_rebuild(ctx.bz2)
    assert overpass.update_overpass(ctx.bz2, CONFIG) is True
    log.info("Docker events: %s", docker.events)
    assert docker.events == [
        "remove volume",
        f"run {CONTAINER}-init",
        f"remove {CONTAINER}-init",
        f"run {CONTAINER}",
    ]
    serving = docker.containers_by_name[CONTAINER]
    assert serving.options["ports"] == {"80/tcp": 8080}
    assert serving.options["volumes"] == {VOLUME: {"bind": "/db", "mode": "rw"}}
    assert not overpass.needs_rebuild(ctx.bz2)


def test_init_container_imports_the_bz2_read_only(
    docker: FakeDocker, ctx: Context, monkeypatch: pytest.MonkeyPatch
) -> None:
    runs: list[dict[str, Any]] = []
    original = docker.run

    def recording_run(image: str, name: str, **options: Any) -> FakeContainer:
        runs.append({"image": image, "name": name, **options})
        return original(image, name, **options)

    monkeypatch.setattr(docker, "run", recording_run)
    overpass.update_overpass(ctx.bz2, CONFIG)
    init = runs[0]
    assert init["image"] == "wiktorn/overpass-api"
    assert init["environment"]["OVERPASS_MODE"] == "init"
    assert init["environment"]["OVERPASS_PLANET_URL"] == (
        "file:///input/centro-latest.osm.bz2"
    )
    assert init["volumes"][str(ctx.bz2.path.parent)] == {
        "bind": "/input",
        "mode": "ro",
    }


def test_same_bz2_does_nothing(docker: FakeDocker, ctx: Context) -> None:
    overpass.update_overpass(ctx.bz2, CONFIG)
    docker.events.clear()
    assert overpass.update_overpass(ctx.bz2, CONFIG) is False
    assert docker.events == []


def test_stopped_container_is_started(docker: FakeDocker, ctx: Context) -> None:
    overpass.update_overpass(ctx.bz2, CONFIG)
    docker.containers_by_name[CONTAINER].status = "exited"
    docker.events.clear()
    assert overpass.update_overpass(ctx.bz2, CONFIG) is False
    assert docker.events == [f"start {CONTAINER}"]


def test_new_bz2_rebuilds(docker: FakeDocker, ctx: Context) -> None:
    overpass.update_overpass(ctx.bz2, CONFIG)
    old_source = docker.containers_by_name[CONTAINER].labels[SOURCE_LABEL]
    ctx.bz2.convert_from(ctx.pbf)  # a new conversion
    assert overpass.needs_rebuild(ctx.bz2)
    docker.events.clear()
    assert overpass.update_overpass(ctx.bz2, CONFIG) is True
    assert docker.events[:2] == [f"remove {CONTAINER}", "remove volume"]
    assert docker.containers_by_name[CONTAINER].labels[SOURCE_LABEL] != old_source


def test_failed_build_raises_with_the_logs_and_serves_nothing(
    docker: FakeDocker, ctx: Context
) -> None:
    docker.init_exit_code = 1
    with pytest.raises(RuntimeError, match="exit 1") as error:
        overpass.update_overpass(ctx.bz2, CONFIG)
    log.info("Raised as expected: %s", error.value)
    assert "bzip2 error" in str(error.value)
    assert docker.containers_by_name == {}  # init removed, nothing started
    assert overpass.needs_rebuild(ctx.bz2)  # so the next run tries again


def test_stop_keeps_container_and_database(docker: FakeDocker, ctx: Context) -> None:
    overpass.update_overpass(ctx.bz2, CONFIG)
    docker.events.clear()
    assert overpass.stop_overpass() is True
    assert docker.events == [f"stop {CONTAINER}"]
    assert overpass.stop_overpass() is False  # already stopped
    assert not overpass.needs_rebuild(ctx.bz2)  # enabling it again only starts it


def test_stop_without_overpass_or_docker_does_nothing(
    docker: FakeDocker, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert overpass.stop_overpass() is False  # no container

    def unreachable() -> None:
        raise DockerException("Docker is not running")

    monkeypatch.setattr("docker.from_env", unreachable)
    assert overpass.stop_overpass() is False


def test_serving_container_survives_reboots_but_not_a_stop(
    docker: FakeDocker, ctx: Context
) -> None:
    overpass.update_overpass(ctx.bz2, CONFIG)
    policy = docker.containers_by_name[CONTAINER].options["restart_policy"]
    assert policy == {"Name": "unless-stopped"}


# --- geosync serve and update ----------------------------------------------------


@pytest.fixture
def restored(tmp_path: Path) -> BZ2:
    """Another file, as given to ``geosync serve``: e.g. a restored version."""
    pbf = PBF(tmp_path / "centro-rec-4060.osm.pbf")
    write_pbf(pbf.path, 4060)
    bz2 = BZ2(tmp_path / "centro-rec-4060.osm.bz2")
    bz2.convert_from(pbf)
    return bz2


def test_update_leaves_a_running_serve_alone(
    docker: FakeDocker, ctx: Context, restored: BZ2
) -> None:
    overpass.update_overpass(restored, CONFIG, owner=overpass.SERVE)
    docker.events.clear()
    assert not overpass.needs_rebuild(ctx.bz2)
    assert overpass.update_overpass(ctx.bz2, CONFIG) is False
    assert docker.events == []


def test_stopping_a_serve_hands_overpass_back_to_update(
    docker: FakeDocker, ctx: Context, restored: BZ2
) -> None:
    overpass.update_overpass(restored, CONFIG, owner=overpass.SERVE)
    assert overpass.stop_overpass() is True
    assert overpass.needs_rebuild(ctx.bz2)
    assert overpass.update_overpass(ctx.bz2, CONFIG) is True
    labels = docker.containers_by_name[CONTAINER].labels
    assert labels[overpass.OWNER_LABEL] == overpass.UPDATE


def test_serve_takes_over_from_update(
    docker: FakeDocker, ctx: Context, restored: BZ2
) -> None:
    overpass.update_overpass(ctx.bz2, CONFIG)
    assert overpass.update_overpass(restored, CONFIG, owner=overpass.SERVE) is True
    labels = docker.containers_by_name[CONTAINER].labels
    assert labels[SOURCE_LABEL].startswith(restored.path.name)
    assert labels[overpass.OWNER_LABEL] == overpass.SERVE


def test_disabled_update_keeps_a_serve_running(
    docker: FakeDocker, restored: BZ2
) -> None:
    overpass.update_overpass(restored, CONFIG, owner=overpass.SERVE)
    assert overpass.stop_overpass(keep_served=True) is False
    assert docker.containers_by_name[CONTAINER].status == "running"
    assert overpass.stop_overpass() is True  # geosync stop


def test_serve_of_the_extract_file_stays_with_update(
    docker: FakeDocker, ctx: Context
) -> None:
    """Serving the extract's own BZ2 by hand: update rebuilds it when it changes."""
    overpass.update_overpass(ctx.bz2, CONFIG, owner=overpass.SERVE)
    assert overpass.update_overpass(ctx.bz2, CONFIG) is False  # same file
    ctx.bz2.convert_from(ctx.pbf)  # a new conversion
    assert overpass.update_overpass(ctx.bz2, CONFIG) is True
