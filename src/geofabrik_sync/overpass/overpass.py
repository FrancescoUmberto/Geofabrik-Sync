"""
Run Overpass in Docker (``wiktorn/overpass-api``) on the BZ2 of an extract.

There are no diffs: when the BZ2 changes, the database is built again from it.
The state lives in Docker, not in a file: the serving container carries a label with
the BZ2 it was built from, so a missing container, a failed build or a newer BZ2
all lead to a rebuild.
"""

from contextlib import suppress

import docker
from docker.errors import DockerException, NotFound
from docker.models.containers import Container

from ..config import OverpassConfig
from ..log import Logger
from ..state import Context

log = Logger(__name__)

CONTAINER = "geofabrik-sync-overpass"
VOLUME = "geofabrik-sync-overpass-db"  # a Docker volume: no root-owned files on disk
SOURCE_LABEL = "geofabrik-sync.source"
# Lower than the image default (16): with 16, a 2 GB Docker VM runs out of memory
# while importing a whole region such as europe/italy/sud.
FLUSH_SIZE = "4"
INIT_TIMEOUT = 6 * 3600  # seconds; a whole region took about 13 minutes


def needs_rebuild(ctx: Context) -> bool:
    """Whether the database must be built again from ``ctx.bz2``."""
    container = _container(docker.from_env())
    return container is None or container.labels.get(SOURCE_LABEL) != _source(ctx)


def update_overpass(ctx: Context, config: OverpassConfig) -> bool:
    """
    Make Overpass serve the current BZ2 of ``ctx``, rebuilding it if needed.

    During a rebuild Overpass does not answer.

    :return: True if the database was built again.
    :raises RuntimeError: if the build fails; the container's last log lines say why.
    :raises docker.errors.DockerException: if Docker is not reachable.
    """
    client = docker.from_env()
    container = _container(client)
    if container is not None and container.labels.get(SOURCE_LABEL) == _source(ctx):
        if container.status != "running":
            log.info("%s: starting Overpass", ctx.extract)
            container.start()
        return False

    log.info(
        "%s: building the Overpass database from %s", ctx.extract, ctx.bz2.path.name
    )
    if container is not None:
        container.remove(force=True)
    with suppress(NotFound):
        client.volumes.get(VOLUME).remove(force=True)
    _build(client, ctx, config)
    client.containers.run(  # type: ignore[call-overload]  # see restart_policy
        config.image,
        name=CONTAINER,
        detach=True,
        environment={"OVERPASS_META": "no"},
        volumes={VOLUME: {"bind": "/db", "mode": "rw"}},
        ports={"80/tcp": config.port},
        labels={SOURCE_LABEL: _source(ctx)},
        # After a crash or a reboot, but not after stop_overpass(). The stubs miss
        # "unless-stopped", which Docker supports.
        restart_policy={"Name": "unless-stopped"},
    )
    log.info("%s: Overpass is serving on port %d", ctx.extract, config.port)
    return True


def stop_overpass() -> bool:
    """
    Stop Overpass, if it is running. Container and database are kept, so enabling
    it again with the same BZ2 only starts it.

    :return: True if it was running. Without Docker there is nothing to stop.
    """
    try:
        container = _container(docker.from_env())
    except DockerException:
        log.debug("Docker is not reachable: no Overpass to stop")
        return False
    if container is None or container.status != "running":
        return False
    log.info("Stopping Overpass: it is disabled")
    container.stop(timeout=30)
    return True


def _build(client: docker.DockerClient, ctx: Context, config: OverpassConfig) -> None:
    """Import the BZ2 into the volume, in a container that stops when done."""
    container = client.containers.run(
        config.image,
        name=f"{CONTAINER}-init",
        detach=True,
        environment={
            "OVERPASS_MODE": "init",
            "OVERPASS_META": "no",
            "OVERPASS_PLANET_URL": f"file:///input/{ctx.bz2.path.name}",
            "OVERPASS_STOP_AFTER_INIT": "true",
            "OVERPASS_FLUSH_SIZE": FLUSH_SIZE,
        },
        volumes={
            VOLUME: {"bind": "/db", "mode": "rw"},
            str(ctx.bz2.path.parent): {"bind": "/input", "mode": "ro"},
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


def _source(ctx: Context) -> str:
    """The BZ2 and its version: a new conversion changes the modification time."""
    return f"{ctx.bz2.path.name}@{ctx.bz2.path.stat().st_mtime_ns}"
