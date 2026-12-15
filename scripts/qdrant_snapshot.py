"""Ship the report_chunks collection to a host without a Qdrant service.

    uv run python -m scripts.qdrant_snapshot export      # local Qdrant -> data/snapshots/*.snapshot
    python -m scripts.qdrant_snapshot restore            # in the container, at start-up

`restore` waits for the Qdrant inside the container and, if the collection is missing,
downloads QDRANT_SNAPSHOT_URL (checked against QDRANT_SNAPSHOT_SHA256 when set) and uploads it
to that Qdrant. Python does the download, not Qdrant, so it trusts the system certificates
(SSL_CERT_FILE) and reports progress. Search results are identical to local: same Qdrant
version, same data.
"""

import argparse
import hashlib
import os
import sys
import time
from pathlib import Path
from typing import Any

import httpx

COLLECTION = "report_chunks"  # ingestion.loaders.chunks_to_qdrant.COLLECTION (no heavy import)
OUT = Path("data/snapshots")


def call(url: str, method: str = "GET", body: dict[str, Any] | None = None,
         timeout: float = 30, key: str | None = None) -> Any:  # fmt: skip
    """A Qdrant REST call (httpx: http and https only); raises on an error status."""
    headers = {"api-key": key} if key else {}
    response = httpx.request(method, url, json=body, timeout=timeout, headers=headers)
    response.raise_for_status()
    return response.json()


def export() -> None:
    from core.settings import get_settings

    settings = get_settings()
    base = settings.qdrant_url.rstrip("/")
    key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    print(f"snapshotting {COLLECTION} at {base}…")
    name = call(f"{base}/collections/{COLLECTION}/snapshots?wait=true", "POST", {},
                timeout=900, key=key)["result"]["name"]  # fmt: skip
    OUT.mkdir(parents=True, exist_ok=True)
    target = OUT / name
    digest = hashlib.sha256()
    with httpx.stream(
        "GET",
        f"{base}/collections/{COLLECTION}/snapshots/{name}",
        headers={"api-key": key} if key else {},
        timeout=900,
    ) as response:
        response.raise_for_status()
        with target.open("wb") as f:
            for chunk in response.iter_bytes(1 << 20):
                f.write(chunk)
                digest.update(chunk)
    points = call(f"{base}/collections/{COLLECTION}", key=key)["result"]["points_count"]
    print(f"wrote {target} ({target.stat().st_size / 1e6:.0f} MB, {points} points)")
    print(f"QDRANT_SNAPSHOT_SHA256={digest.hexdigest()}")


def download(url: str, path: Path, sha256: str | None) -> None:
    """Stream the snapshot to disk, printing progress; stop if the checksum does not match."""
    digest, done, shown = hashlib.sha256(), 0, -1
    with httpx.stream("GET", url, follow_redirects=True, timeout=60) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0))
        with path.open("wb") as f:
            for chunk in response.iter_bytes(1 << 20):
                f.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                percent = done * 100 // total if total else 0
                if percent // 10 != shown:
                    shown = percent // 10
                    print(f"snapshot download {done >> 20} MB ({percent}%)", flush=True)
    if sha256 and digest.hexdigest() != sha256:
        path.unlink()
        sys.exit("snapshot checksum mismatch: not loading it")


def restore() -> None:
    base = os.environ.get("QDRANT_URL", "http://127.0.0.1:6333").rstrip("/")
    url = os.environ["QDRANT_SNAPSHOT_URL"]
    for _ in range(120):  # Qdrant starts in a few seconds
        try:  # /readyz answers in plain text, so check the status only
            if httpx.get(f"{base}/readyz", timeout=2).is_success:
                break
        except httpx.HTTPError:
            pass
        time.sleep(0.5)
    else:
        sys.exit("qdrant did not start")
    try:
        points = call(f"{base}/collections/{COLLECTION}")["result"]["points_count"]
        print(f"{COLLECTION} already loaded ({points} points)")
        return
    except httpx.HTTPStatusError as error:
        if error.response.status_code != 404:
            raise
    # Into Qdrant's own snapshots folder (in the image: /tmp/qdrant/snapshots), removed after.
    folder = os.environ.get("QDRANT__STORAGE__SNAPSHOTS_PATH", str(OUT))
    path = Path(os.environ.get("QDRANT_SNAPSHOT_TMP", f"{folder}/download.snapshot"))
    path.parent.mkdir(parents=True, exist_ok=True)
    download(url, path, os.environ.get("QDRANT_SNAPSHOT_SHA256"))
    print(f"loading {COLLECTION} into Qdrant…", flush=True)
    with path.open("rb") as f:
        response = httpx.post(
            f"{base}/collections/{COLLECTION}/snapshots/upload",
            params={"priority": "snapshot", "wait": "true"},
            files={"snapshot": (path.name, f, "application/octet-stream")},
            timeout=1800,
        )
    response.raise_for_status()
    path.unlink()
    points = call(f"{base}/collections/{COLLECTION}")["result"]["points_count"]
    print(f"{COLLECTION} ready ({points} points)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=["export", "restore"])
    export() if parser.parse_args().command == "export" else restore()
