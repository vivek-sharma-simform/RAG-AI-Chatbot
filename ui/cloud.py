"""Start the back end inside the UI's own machine, for hosts that only run `streamlit run`
(Streamlit Community Cloud). Off unless FINSIGHT_EMBEDDED=1.

Once per server process, before the first page is drawn:
  1. download the models the API uses (scripts/prefetch_models.py, in a child process so the
     UI process does not keep them in memory);
  2. with QDRANT_SNAPSHOT_URL set: download a pinned, checksum-checked Qdrant binary, run it on
     localhost and restore the index from the snapshot (scripts/qdrant_snapshot.py);
  3. run the API (uvicorn) on localhost:API_PORT and wait until it answers.

The UI then talks to that API exactly as it does anywhere else. Same code, same index and same
answers as the Docker image (infra/docker/app.Dockerfile), which stays the way to run elsewhere.
Standalone (no imports from the backend), like the rest of the UI.
"""

import hashlib
import io
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
ENABLED = os.environ.get("FINSIGHT_EMBEDDED") == "1"
QDRANT_VERSION = "v1.19.2"  # same as the image and docker-compose.yml
QDRANT_ASSET = "qdrant-x86_64-unknown-linux-musl.tar.gz"  # static: runs on any Linux
QDRANT_SHA256 = "50b253243309ed0ae50a19f678f0d0adcc4f0b567b3bd2c5c0c7e02fa8404bb6"
QDRANT_URL = f"https://github.com/qdrant/qdrant/releases/download/{QDRANT_VERSION}/{QDRANT_ASSET}"


def log(message: str) -> None:
    print(f"[finsight start-up] {message}", flush=True)  # shows in the host's logs


def answers(url: str) -> bool:
    try:
        return httpx.get(url, timeout=2).is_success
    except httpx.HTTPError:
        return False


def wait(url: str, seconds: float, process: subprocess.Popen[bytes] | None = None) -> None:
    deadline = time.monotonic() + seconds
    while not answers(url):
        if process is not None and process.poll() is not None:
            raise RuntimeError(f"{url}: the process exited with code {process.returncode}")
        if time.monotonic() > deadline:
            raise RuntimeError(f"{url} did not answer within {seconds:.0f} s")
        time.sleep(0.5)


def qdrant_binary(home: Path) -> Path:
    """The Qdrant release binary, downloaded once and checked against its pinned checksum."""
    binary = home / "bin" / f"qdrant-{QDRANT_VERSION}"
    if binary.exists():
        return binary
    log(f"downloading Qdrant {QDRANT_VERSION}")
    archive = httpx.get(QDRANT_URL, follow_redirects=True, timeout=300).raise_for_status().content
    if hashlib.sha256(archive).hexdigest() != QDRANT_SHA256:
        raise RuntimeError("the Qdrant download does not match its pinned checksum")
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        member = tar.extractfile("qdrant")
        if member is None:
            raise RuntimeError("the Qdrant archive has no qdrant binary")
        binary.parent.mkdir(parents=True, exist_ok=True)
        binary.write_bytes(member.read())
    binary.chmod(0o755)
    return binary


def start() -> None:
    """Bring up models, Qdrant and the API; safe to call again (running parts are kept)."""
    home = Path(os.environ.get("FINSIGHT_HOME", Path.home() / ".cache" / "finsight"))
    os.environ.setdefault("FASTEMBED_CACHE_PATH", str(Path.home() / ".cache" / "fastembed"))
    os.environ.setdefault("REQUIRE_USER_KEYS", "true")  # a public demo spends visitors' quota
    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    api_port = os.environ.setdefault("API_PORT", "8000")
    api = f"http://127.0.0.1:{api_port}"
    os.environ.setdefault("API_URL", api)
    if answers(f"{api}/health"):
        return
    began = time.monotonic()
    prefetch = [sys.executable, str(ROOT / "scripts" / "prefetch_models.py")]
    models = subprocess.Popen(prefetch)  # noqa: S603 (fixed command, no user input)

    if os.environ.get("QDRANT_SNAPSHOT_URL"):
        port = os.environ.setdefault("QDRANT__SERVICE__HTTP_PORT", "6333")
        os.environ.setdefault("QDRANT__SERVICE__GRPC_PORT", str(int(port) + 1))
        os.environ["QDRANT__SERVICE__HOST"] = "127.0.0.1"
        os.environ["QDRANT__STORAGE__STORAGE_PATH"] = str(home / "qdrant" / "storage")
        os.environ["QDRANT__STORAGE__SNAPSHOTS_PATH"] = str(home / "qdrant" / "snapshots")
        os.environ["QDRANT__TELEMETRY_DISABLED"] = "true"
        os.environ["QDRANT_URL"] = f"http://127.0.0.1:{port}"
        os.environ["QDRANT_API_KEY"] = ""
        if not answers(f"{os.environ['QDRANT_URL']}/readyz"):
            (home / "qdrant").mkdir(parents=True, exist_ok=True)
            binary = str(qdrant_binary(home))  # checksum-pinned download
            qdrant = subprocess.Popen([binary], cwd=home / "qdrant")  # noqa: S603
            wait(f"{os.environ['QDRANT_URL']}/readyz", 60, qdrant)
        restore = [sys.executable, "-m", "scripts.qdrant_snapshot", "restore"]
        subprocess.run(restore, cwd=ROOT, check=True)  # noqa: S603 (fixed command)

    if models.wait() != 0:
        raise RuntimeError("downloading the models failed")
    log("starting the API")
    command = [
        sys.executable,
        "-m",
        "uvicorn",
        "api.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        api_port,
    ]
    server = subprocess.Popen(command, cwd=ROOT)  # noqa: S603 (fixed command, no user input)
    wait(f"{api}/health", 120, server)
    log(f"ready in {time.monotonic() - began:.0f} s")
