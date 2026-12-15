"""Restoring the search index from its snapshot when the container starts."""

import hashlib
from pathlib import Path

import httpx
import pytest

from scripts import qdrant_snapshot

SNAPSHOT = b"qdrant snapshot bytes"


def fake_qdrant(requests: list[tuple[str, str]]) -> httpx.MockTransport:
    loaded = False

    def handle(request: httpx.Request) -> httpx.Response:
        nonlocal loaded
        requests.append((request.method, request.url.path))
        if request.url.path == "/readyz":
            return httpx.Response(200, text="all shards are ready")  # plain text, not JSON
        if request.url.path == "/report_chunks.snapshot":
            return httpx.Response(200, content=SNAPSHOT)
        if request.url.path.endswith("/snapshots/upload"):
            assert SNAPSHOT in request.read()
            loaded = True
            return httpx.Response(200, json={"result": True})
        if loaded:
            return httpx.Response(200, json={"result": {"points_count": 47326}})
        return httpx.Response(404, json={"status": {"error": "Not found"}})

    return httpx.MockTransport(handle)


def patch(monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport, tmp: Path) -> None:
    client = httpx.Client(transport=transport)
    monkeypatch.setattr(httpx, "get", lambda url, **kw: client.get(url, **kw))
    monkeypatch.setattr(httpx, "post", lambda url, **kw: client.post(url, **kw))
    monkeypatch.setattr(httpx, "request", lambda m, url, **kw: client.request(m, url, **kw))
    monkeypatch.setattr(httpx, "stream", lambda m, url, **kw: client.stream(m, url))
    monkeypatch.setenv("QDRANT_SNAPSHOT_URL", "https://example.test/report_chunks.snapshot")
    monkeypatch.setenv("QDRANT_SNAPSHOT_TMP", str(tmp / "s.snapshot"))


def test_restore_waits_for_plain_text_readyz_then_loads_the_snapshot(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    requests: list[tuple[str, str]] = []
    transport = fake_qdrant(requests)
    patch(monkeypatch, transport, tmp_path)
    monkeypatch.setenv("QDRANT_SNAPSHOT_SHA256", hashlib.sha256(SNAPSHOT).hexdigest())
    qdrant_snapshot.restore()
    assert ("POST", "/collections/report_chunks/snapshots/upload") in requests
    assert "ready (47326 points)" in capsys.readouterr().out
    assert not (tmp_path / "s.snapshot").exists()  # the download is removed once loaded


def test_a_corrupt_download_is_never_loaded(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    requests: list[tuple[str, str]] = []
    patch(monkeypatch, fake_qdrant(requests), tmp_path)
    monkeypatch.setenv("QDRANT_SNAPSHOT_SHA256", "0" * 64)
    with pytest.raises(SystemExit, match="checksum mismatch"):
        qdrant_snapshot.restore()
    assert not any(path.endswith("/upload") for _, path in requests)
