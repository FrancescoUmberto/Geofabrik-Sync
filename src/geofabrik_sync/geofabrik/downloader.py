from pathlib import Path

import requests

from ..log import Logger
from ..shared import BASE_URL, REQUEST_TIMEOUT, atomic_write, build_state_url
from ..state import ReplicationState

log = Logger(__name__)

CHUNK_SIZE = 1 << 20  # 1 MiB


def download_pbf_file(region: str, country: str, zone: str, base_path: Path) -> Path:
    """
    Download the PBF file for a given region, country, and zone.

    The file is streamed to disk in chunks and renamed into place only when
    complete, so an interrupted download never replaces a good PBF.

    :param base_path: Folder where ``{zone}-latest.osm.pbf`` is saved.
    :return: Path of the downloaded file.
    :raises requests.RequestException: on network or HTTP errors.
    """
    pbf_url = f"{BASE_URL}/{region}/{country}/{zone}/{zone}-latest.osm.pbf"
    target = Path(base_path) / f"{zone}-latest.osm.pbf"
    log.info("Downloading %s to %s", pbf_url, target)
    with requests.get(pbf_url, stream=True, timeout=REQUEST_TIMEOUT) as response:
        response.raise_for_status()
        atomic_write(target, response.iter_content(chunk_size=CHUNK_SIZE))
    log.info(
        "Downloaded %s (%.1f MiB)", target.name, target.stat().st_size / CHUNK_SIZE
    )
    return target


def fetch_remote_state(region: str, country: str, zone: str) -> ReplicationState:
    """
    Fetch the latest published position of an extract from Geofabrik.

    This is the *remote* state: it is returned, not saved, because it says nothing
    about where the local PBF is.

    :raises requests.RequestException: on network or HTTP errors.
    :raises ValueError: if the response is not a valid state file.
    """
    state_url = build_state_url(region, country)
    log.debug("Fetching remote state from %s", state_url)
    response = requests.get(state_url, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    state = ReplicationState.parse(response.text)
    log.info("Remote state from %s: sequence %d", state_url, state.sequence)
    return state
