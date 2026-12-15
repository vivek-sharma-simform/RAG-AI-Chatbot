"""Start-up on Streamlit Community Cloud (ui/cloud.py) and its dependency file."""

import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ui"))

import cloud  # noqa: E402 (ui/ goes on the path first, as Streamlit does)


def test_nothing_starts_when_the_api_already_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cloud, "answers", lambda url: url.endswith("/health"))

    def boom(*_: Any, **__: Any) -> None:
        raise AssertionError("nothing should start")

    monkeypatch.setattr(subprocess, "Popen", boom)
    monkeypatch.setenv("API_PORT", "8999")
    cloud.start()


def tarball(content: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo("qdrant")
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def test_a_tampered_qdrant_download_is_refused(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    archive = tarball(b"not the real binary")
    response = httpx.Response(200, content=archive, request=httpx.Request("GET", cloud.QDRANT_URL))
    monkeypatch.setattr(httpx, "get", lambda *_, **__: response)
    with pytest.raises(RuntimeError, match="checksum"):
        cloud.qdrant_binary(tmp_path)
    assert not (tmp_path / "bin").exists()


def test_the_checked_binary_is_unpacked_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    archive = tarball(b"#!/bin/sh\n")
    request = httpx.Request("GET", cloud.QDRANT_URL)
    calls: list[int] = []

    def get(*_: Any, **__: Any) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, content=archive, request=request)

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(cloud, "QDRANT_SHA256", __import__("hashlib").sha256(archive).hexdigest())
    first = cloud.qdrant_binary(tmp_path)
    assert first.read_bytes() == b"#!/bin/sh\n" and first.stat().st_mode & 0o111
    assert cloud.qdrant_binary(tmp_path) == first and len(calls) == 1


@pytest.mark.skipif(shutil.which("uv") is None, reason="needs uv")
def test_ui_requirements_match_the_lockfile() -> None:
    """Streamlit Cloud installs ui/requirements.txt (it wins over the root uv.lock), so it must be
    the lockfile's app dependencies: regenerate with the command in the file's README note."""
    exported = subprocess.run(
        [shutil.which("uv") or "uv", "export", "--no-default-groups", "--no-hashes",
         "--no-emit-project", "--no-header", "--format", "requirements-txt", "--frozen", "-q"],
        cwd=ROOT, capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    assert (ROOT / "ui" / "requirements.txt").read_text() == exported, (
        "regenerate: uv export --no-default-groups --no-hashes --no-emit-project --no-header "
        "--format requirements-txt -o ui/requirements.txt"
    )
