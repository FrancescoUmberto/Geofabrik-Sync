"""Cut an area out of an OSM file: ``geosync extract`` and ``geosync.extract()``."""

from collections.abc import Sequence
from pathlib import Path

from .log import Logger
from .state import BBox, as_bbox, write_area

log = Logger(__name__)


def extract(
    source: Path | str,
    bbox: BBox | Sequence[float],
    target: Path | str | None = None,
) -> Path:
    """
    Write the area ``bbox`` of ``source`` to a new file.

    Ways crossing the border stay whole, with all their nodes; relations keep only
    the members selected anyway (the ``complete_ways`` strategy of osmium). The
    replication header is not kept: the diffs of the whole region do not apply to
    an area.

    :param bbox: ``[min_lon, min_lat, max_lon, max_lat]``, or a ``BBox``.
    :param target: Its extension sets the format: ``.osm.pbf``, ``.osm.bz2``,
        ``.osm``. Default: next to ``source``, ``{name}_{bbox}.osm.pbf``. An existing
        file is replaced.
    :return: The path of the new file.
    :raises ValueError: if ``bbox`` is invalid.
    :raises FileNotFoundError: if ``source`` does not exist.
    :raises RuntimeError: if ``source`` cannot be read.
    """
    source = Path(source)
    if not source.is_file():
        raise FileNotFoundError(f"No such file: {source}")
    area = as_bbox(bbox)
    name = source.name.split(".", 1)[0]
    path = Path(target) if target else source.with_name(f"{name}_{area}.osm.pbf")
    log.info("Extracting %s from %s to %s", area, source.name, path)
    write_area(source, path, area)
    return path
