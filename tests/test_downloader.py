"""Downloader tests. ``requests.get`` is replaced by a fake: no network is used."""

from collections.abc import Iterator
from pathlib import Path
from types import TracebackType
from typing import Any

import pytest
import requests

from geofabrik_sync.geofabrik import downloader
from geofabrik_sync.log import Logger, LogLevel
from geofabrik_sync.state import Context, ReplicationState
from tests.test_state import GEOFABRIK_STATE, POSITION

log = Logger(__name__, level=LogLevel.DEBUG)

CENTRO = "europe/italy/centro"
BASE = "https://download.geofabrik.de"


class FakeResponse:
    """The parts of ``requests.Response`` the downloader uses."""

    def __init__(
        self,
        url: str,
        status: int = 200,
        chunks: list[bytes] | None = None,
        text: str = "",
        fail_after: int | None = None,
    ) -> None:
        self.url = url
        self.status_code = status
        self.chunks = chunks or []
        self.headers = {"Content-Length": str(sum(map(len, self.chunks)))}
        self.text = text
        self.fail_after = fail_after  # raise after this many chunks

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code} for {self.url}")

    def iter_content(self, chunk_size: int) -> Iterator[bytes]:
        for i, chunk in enumerate(self.chunks):
            if i == self.fail_after:
                raise requests.ConnectionError("connection dropped")
            yield chunk

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        pass


class FakeGet:
    """Replacement for ``requests.get`` that records every call."""

    def __init__(self, **response: Any) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, url: str, **kwargs: Any) -> FakeResponse:
        log.info("requests.get(%s, %s)", url, kwargs)
        self.calls.append((url, kwargs))
        return FakeResponse(url, **self.response)


@pytest.fixture
def ctx(tmp_path: Path) -> Context:
    return Context(CENTRO, tmp_path)


def fake_get(monkeypatch: pytest.MonkeyPatch, **response: Any) -> FakeGet:
    get = FakeGet(**response)
    monkeypatch.setattr(downloader.requests, "get", get)
    return get


def files_in(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir())


# --- download_pbf_file -----------------------------------------------------------


def test_download_writes_the_pbf_where_context_looks(
    monkeypatch: pytest.MonkeyPatch, ctx: Context, tmp_path: Path
) -> None:
    fake_get(monkeypatch, chunks=[b"PBF-", b"DATA"])
    result = downloader.download_pbf_file(ctx)
    log.info("Returned %s; files: %s", result, files_in(tmp_path))
    assert result == ctx.pbf.path
    assert ctx.pbf.path.is_file()  # a file, not a folder named like the PBF
    assert ctx.pbf.path.read_bytes() == b"PBF-DATA"
    assert files_in(tmp_path) == ["centro-latest.osm.pbf"]


def test_download_requests_the_right_url_streaming_with_timeout(
    monkeypatch: pytest.MonkeyPatch, ctx: Context
) -> None:
    get = fake_get(monkeypatch, chunks=[b"x"])
    downloader.download_pbf_file(ctx)
    [(url, kwargs)] = get.calls
    assert url == f"{BASE}/{CENTRO}/centro-latest.osm.pbf"
    assert kwargs["stream"] is True
    assert kwargs["timeout"] > 0


def test_download_http_error_keeps_existing_pbf(
    monkeypatch: pytest.MonkeyPatch, ctx: Context, tmp_path: Path
) -> None:
    ctx.pbf.path.write_bytes(b"good old PBF")
    fake_get(monkeypatch, status=503)
    with pytest.raises(requests.HTTPError) as error:
        downloader.download_pbf_file(ctx)
    log.info("Raised as expected: %s; files: %s", error.value, files_in(tmp_path))
    assert ctx.pbf.path.read_bytes() == b"good old PBF"
    assert files_in(tmp_path) == ["centro-latest.osm.pbf"]


def test_download_interrupted_keeps_existing_pbf(
    monkeypatch: pytest.MonkeyPatch, ctx: Context, tmp_path: Path
) -> None:
    ctx.pbf.path.write_bytes(b"good old PBF")
    fake_get(monkeypatch, chunks=[b"new-", b"never-arrives"], fail_after=1)
    with pytest.raises(requests.ConnectionError):
        downloader.download_pbf_file(ctx)
    log.info("After the interruption: files %s", files_in(tmp_path))
    assert ctx.pbf.path.read_bytes() == b"good old PBF"
    assert files_in(tmp_path) == ["centro-latest.osm.pbf"]  # no temporary file left


# --- fetch_remote_state ----------------------------------------------------------


def test_fetch_remote_state_reads_the_zone_state(
    monkeypatch: pytest.MonkeyPatch, ctx: Context, tmp_path: Path
) -> None:
    get = fake_get(monkeypatch, text=GEOFABRIK_STATE)
    state = downloader.fetch_remote_state(ctx)
    log.info("Remote state: %r", state)
    [(url, kwargs)] = get.calls
    assert url == f"{BASE}/{CENTRO}/updates/state.txt"
    assert kwargs["timeout"] > 0
    assert state == POSITION
    assert files_in(tmp_path) == []  # the remote state is returned, never saved


def test_fetch_remote_state_rejects_html(
    monkeypatch: pytest.MonkeyPatch, ctx: Context
) -> None:
    """What the server returns for the updates folder instead of state.txt."""
    fake_get(monkeypatch, text="<html><body>Index of /updates</body></html>")
    with pytest.raises(ValueError) as error:
        downloader.fetch_remote_state(ctx)
    log.info("Raised as expected: %s", error.value)


def test_fetch_remote_state_http_error(
    monkeypatch: pytest.MonkeyPatch, ctx: Context
) -> None:
    fake_get(monkeypatch, status=404)
    with pytest.raises(requests.HTTPError):
        downloader.fetch_remote_state(ctx)


def test_remote_state_is_a_replication_state(
    monkeypatch: pytest.MonkeyPatch, ctx: Context
) -> None:
    fake_get(monkeypatch, text=GEOFABRIK_STATE)
    assert isinstance(downloader.fetch_remote_state(ctx), ReplicationState)
