"""
Overpass on any OSM file: ``geosync serve`` and ``geosync stop``, which need no
configuration. Both need the ``overpass`` extra.
"""

from collections.abc import Sequence
from pathlib import Path

from .config import OverpassConfig, overpass_installed
from .state import BZ2, PBF, BBox, as_bbox

MISSING_EXTRA = "Overpass needs the overpass extra: pip install 'geosync[overpass]'"


def serve(
    source: Path | str,
    bbox: BBox | Sequence[float] | None = None,
    port: int = OverpassConfig.port,
    image: str = OverpassConfig.image,
) -> Path:
    """
    Serve ``source`` with Overpass, e.g. a version rebuilt by ``restore``.

    ``source`` is converted to a BZ2 next to it, ``{name}[_{bbox}].osm.bz2``, unless
    that is already newer; the database is built again only if the BZ2 changed.
    ``update`` leaves this instance alone while it runs; ``stop_overpass()`` hands
    Overpass back to it.

    :param bbox: Serve only this area: ``[min_lon, min_lat, max_lon, max_lat]``.
    :return: The BZ2 that Overpass serves.
    :raises FileNotFoundError: if ``source`` does not exist.
    :raises RuntimeError: if the overpass extra is missing, ``source`` cannot be
        read, or the build fails.
    :raises docker.errors.DockerException: if Docker is not reachable.
    """
    if not overpass_installed():
        raise RuntimeError(MISSING_EXTRA)
    from .overpass import overpass

    config = OverpassConfig(image=image, port=port)  # validates the port
    pbf = PBF(Path(source))
    if not pbf.exists():
        raise FileNotFoundError(f"No such file: {pbf.path}")
    area = as_bbox(bbox) if bbox is not None else None
    name = pbf.path.name.split(".", 1)[0] + (f"_{area}" if area else "")
    bz2 = BZ2(pbf.path.with_name(f"{name}.osm.bz2"), area)
    if bz2.outdated(pbf):
        bz2.convert_from(pbf)
    overpass.update_overpass(bz2, config, owner=overpass.SERVE)
    return bz2.path


def stop_overpass() -> bool:
    """
    Stop Overpass, whoever started it, keeping its database. After it, ``update``
    takes Overpass back if it is enabled.

    :return: True if it was running.
    :raises RuntimeError: if the overpass extra is missing.
    """
    if not overpass_installed():
        raise RuntimeError(MISSING_EXTRA)
    from .overpass import overpass

    return overpass.stop_overpass()
