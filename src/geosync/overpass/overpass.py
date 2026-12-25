"""
Run Overpass in Docker (``wiktorn/overpass-api``) on a BZ2: the extract's, kept up
to date by ``update``, or any file given to ``geosync serve``.

There are no diffs: when the BZ2 changes, the database is built again from it.
The state lives in Docker, not in a file: the serving container carries a label with
the BZ2 it was built from, so a missing container, a failed build or a newer BZ2
all lead to a rebuild. Another label says who started it, so that ``update`` does
not take over an instance started by ``geosync serve`` while it runs.
"""

from contextlib import suppress

import docker
from docker.errors import DockerException, NotFound
from docker.models.containers import Container

from ..config import OverpassConfig
from ..log import Logger
from ..state import BZ2

log = Logger(__name__)

CONTAINER = "geosync-overpass"
VOLUME = "geosync-overpass-db"  # a Docker volume: no root-owned files on disk
SOURCE_LABEL = "geosync.source"
OWNER_LABEL = "geosync.owner"  # who started it: UPDATE or SERVE
UPDATE, SERVE = "update", "serve"
# Lower than the image default (16): with 16, a 2 GB Docker VM runs out of memory
# while importing a whole region such as europe/italy/sud.
FLUSH_SIZE = "4"
INIT_TIMEOUT = 6 * 3600  # seconds; a whole region took about 13 minutes


def needs_rebuild(bz2: BZ2) -> bool:
    """Whether ``update_overpass(bz2, config)`` would build the database again."""
    container = _container(docker.from_env())
    if container is not None and _served_by_hand(container, bz2):
        return False
    return container is None or container.labels.get(SOURCE_LABEL) != _source(bz2)


def update_overpass(bz2: BZ2, config: OverpassConfig, owner: str = UPDATE) -> bool:
    """
    Make Overpass serve ``bz2``, rebuilding it if needed.

    :param owner: ``"update"``, the default, leaves alone an instance that
        ``geosync serve`` started and that is still running: stopping it hands
        Overpass back. ``"serve"`` always takes over.
    :return: True if the database was built again.
    :raises RuntimeError: if the build fails; the container's last log lines say why.
    :raises docker.errors.DockerException: if Docker is not reachable.
    """
    client = docker.from_env()
    container = _container(client)
    if owner == UPDATE and container is not None and _served_by_hand(container, bz2):
        log.info(
            "Overpass serves %s, started by geosync serve: left as is",
            container.labels.get(SOURCE_LABEL, "").split("@")[0],
        )
        return False
    if container is not None and container.labels.get(SOURCE_LABEL) == _source(bz2):
        if container.status != "running":
            log.info("Starting Overpass on %s", bz2.path.name)
            container.start()
        return False

    log.info("Building the Overpass database from %s", bz2.path.name)
    if container is not None:
        container.remove(force=True)
    with suppress(NotFound):
        client.volumes.get(VOLUME).remove(force=True)
    _build(client, bz2, config)
    client.containers.run(  # type: ignore[call-overload]  # see restart_policy
        config.image,
        name=CONTAINER,
        detach=True,
        environment={"OVERPASS_META": "no"},
        volumes={VOLUME: {"bind": "/db", "mode": "rw"}},
        ports={"80/tcp": config.port},
        labels={SOURCE_LABEL: _source(bz2), OWNER_LABEL: owner},
        # After a crash or a reboot, but not after stop_overpass(). The stubs miss
        # "unless-stopped", which Docker supports.
        restart_policy={"Name": "unless-stopped"},
    )
    log.info("Overpass is serving %s on port %d", bz2.path.name, config.port)
    return True


def stop_overpass(keep_served: bool = False) -> bool:
    """
    Stop Overpass, if it is running. Container and database are kept, so serving
    the same BZ2 again only starts it.

    :param keep_served: Leave alone an instance started by ``geosync serve``: what
        ``update`` does when Overpass is disabled.
    :return: True if it was running. Without Docker there is nothing to stop.
    """
    try:
        container = _container(docker.from_env())
    except DockerException:
        log.debug("Docker is not reachable: no Overpass to stop")
        return False
    if container is None or container.status != "running":
        return False
    if keep_served and container.labels.get(OWNER_LABEL) == SERVE:
        return False
    log.info("Stopping Overpass")
    container.stop(timeout=30)
    return True


def _build(client: docker.DockerClient, bz2: BZ2, config: OverpassConfig) -> None:
    """Import the BZ2 into the volume, in a container that stops when done."""
    container = client.containers.run(
        config.image,
        name=f"{CONTAINER}-init",
        detach=True,
        environment={
            "OVERPASS_MODE": "init",
            "OVERPASS_META": "no",
            "OVERPASS_PLANET_URL": f"file:///input/{bz2.path.name}",
            "OVERPASS_STOP_AFTER_INIT": "true",
            "OVERPASS_FLUSH_SIZE": FLUSH_SIZE,
        },
        volumes={
            VOLUME: {"bind": "/db", "mode": "rw"},
            str(bz2.path.parent): {"bind": "/input", "mode": "ro"},
        },
    )
    try:
        status = container.wait(timeout=INIT_TIMEOUT)["StatusCode"]
        if status != 0:
            tail = container.logs(tail=10).decode(errors="replace").strip()
            raise RuntimeError(f"Overpass build failed (exit {status}):\n{tail}")
    finally:
        container.remove(force=True)


def _container(client: docker.DockerClient) -> Container | None:
    try:
        return client.containers.get(CONTAINER)
    except NotFound:
        return None


def _served_by_hand(container: Container, bz2: BZ2) -> bool:
    """Whether ``geosync serve`` started ``container`` on another file, and it runs."""
    source = container.labels.get(SOURCE_LABEL, "").split("@")[0]
    return (
        container.labels.get(OWNER_LABEL) == SERVE
        and container.status == "running"
        and source != bz2.path.name
    )


def _source(bz2: BZ2) -> str:
    """The BZ2 and its version: a new conversion changes the modification time."""
    return f"{bz2.path.name}@{bz2.path.stat().st_mtime_ns}"
