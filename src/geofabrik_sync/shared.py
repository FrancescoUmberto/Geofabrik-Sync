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

def build_state_url(region: str, country: str) -> str:
    """
    Construct the URL for the state.txt file based on the region, country, and zone.

    :param region: The region name (e.g., "europe").
    :param country: The country name (e.g., "germany").
    :param zone: The zone name (e.g., "north").

    :type region: str
    :type country: str
    :type zone: str

    :return: The constructed URL for the state.txt file.
    :rtype: str
    """
    return f"{BASE_URL}/{region}/{country}/updates/state.txt"
