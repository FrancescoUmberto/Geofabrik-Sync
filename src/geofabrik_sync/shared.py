import os
import tempfile
from collections.abc import Iterable
from pathlib import Path

BASE_URL: str = "https://download.geofabrik.de"
REQUEST_TIMEOUT: float = 60.0


def atomic_write(path: Path, chunks: Iterable[bytes]) -> None:
    """
    Write ``chunks`` to ``path`` so that readers see either the old or the new file.

    Data goes to a temporary file in the same folder, which is then renamed over
    ``path``; an interrupted write leaves ``path`` untouched.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            for chunk in chunks:
                f.write(chunk)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def normalize_extract(extract: str) -> str:
    """
    Strip leading/trailing slashes from an extract path.

    :raises ValueError: if the path is empty or has empty segments.
    """
    parts = extract.strip("/").split("/")
    if any(not part for part in parts):
        raise ValueError(f"Invalid extract path: {extract!r}")
    return "/".join(parts)


def updates_url(extract: str) -> str:
    """
    Return the URL of the ``updates`` folder for an extract.

    ::param extract: normalized extract path, i.e. ``Context.extract``.
    :return: The URL of the ``updates`` folder.
    :rtype: str
    """
    return f"{BASE_URL}/{extract}/updates"


def state_url(extract: str) -> str:
    """
    Return the URL of the ``state.txt`` file for an extract.

    ::param extract: normalized extract path, i.e. ``Context.extract``.
    :return: The URL of the ``state.txt`` file.
    :rtype: str
    """
    return f"{updates_url(extract)}/state.txt"


def download_url(extract: str) -> str:
    """
    Return the URL of the ``{zone}-latest.osm.pbf`` file for an extract.

    ::param extract: normalized extract path, i.e. ``Context.extract``.
    :return: The URL of the PBF file.
    :rtype: str
    """
    zone = extract.split("/")[-1]
    return f"{BASE_URL}/{extract}/{zone}-latest.osm.pbf"
