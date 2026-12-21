from collections.abc import Iterable, Iterator
from pathlib import Path

import requests
from tqdm import tqdm

from ..log import Logger
from ..shared import REQUEST_TIMEOUT, atomic_write, download_url, state_url
from ..state import Context, ReplicationState

log = Logger(__name__)

CHUNK_SIZE = 1 << 20  # 1 MiB


def download_pbf_file(ctx: Context) -> Path:
    """
    Download the PBF file for a given extract from Geofabrik.

    The file is streamed to disk in chunks and renamed into place only when
    complete, so an interrupted download never replaces a good PBF.

    :param ctx: Context of the extract to download.
    :return: Path of the downloaded file.
    :raises requests.RequestException: on network or HTTP errors.
    """
    pbf_url = download_url(ctx.extract)
    target = Path(ctx.pbf.path)
    log.info("Downloading %s to %s", pbf_url, target)
    with requests.get(pbf_url, stream=True, timeout=REQUEST_TIMEOUT) as response:
        response.raise_for_status()
        size = int(response.headers.get("Content-Length", 0)) or None
        chunks = response.iter_content(chunk_size=CHUNK_SIZE)
        atomic_write(target, _with_progress(chunks, size, ctx.extract))
    log.info(
        "Downloaded %s (%.1f MiB)", target.name, target.stat().st_size / CHUNK_SIZE
    )
    return target


def _with_progress(
    chunks: Iterable[bytes], size: int | None, label: str
) -> Iterator[bytes]:
    """Yield ``chunks`` while drawing a progress bar, only if stderr is a terminal."""
    with tqdm(total=size, desc=label, unit="B", unit_scale=True, disable=None) as bar:
        for chunk in chunks:
            bar.update(len(chunk))
            yield chunk


def fetch_remote_state(ctx: Context) -> ReplicationState:
    """
    Fetch the latest published position of an extract from Geofabrik.

    This is the *remote* state: it is returned, not saved, because it says nothing
    about where the local PBF is.

    :raises requests.RequestException: on network or HTTP errors.
    :raises ValueError: if the response is not a valid state file.
    """
    state_ctx_url = state_url(ctx.extract)
    log.debug("Fetching remote state from %s", state_ctx_url)
    response = requests.get(state_ctx_url, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    state = ReplicationState.parse(response.text)
    log.info("Remote state from %s: sequence %d", state_ctx_url, state.sequence)
    return state
