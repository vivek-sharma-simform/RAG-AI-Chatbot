"""Deploy the serving image to a Hugging Face Space (Docker SDK): the Space builds it itself.

    uv run python -m scripts.deploy_space            # code + settings
    uv run python -m scripts.deploy_space --code     # code only (what CI runs on each merge)

Uploads exactly the files the image is built from (the .dockerignore allow-list), the Dockerfile
at the repo root (where Spaces look for it) and a Space README. Settings go in as Space secrets
and variables: visitors bring their own LLM keys (REQUIRE_USER_KEYS), the agent reads Neon as the
read-only role, traces go to Langfuse Cloud, Qdrant runs inside the container from the snapshot
in the public dataset, and citations open the PDFs there too.

Reads from the environment or .env: HF_TOKEN, HF_USERNAME, and for settings
NEON_DATABASE_URL_READONLY and LANGFUSE_CLOUD_{PUBLIC_KEY,SECRET_KEY,HOST}. Files come from git
(committed state), so commit before deploying.
"""

import argparse
import fnmatch
import os
import shutil
import subprocess
from pathlib import Path

from dotenv import dotenv_values
from huggingface_hub import CommitOperationAdd, CommitOperationDelete, HfApi

GIT = shutil.which("git") or "git"
SPACE = "finsight"
DATASET = "finsight-reports"
DOCKERFILE = "infra/docker/app.Dockerfile"
SNAPSHOT = "snapshots/report_chunks.snapshot"
README = """---
title: FinSight
emoji: 📊
colorFrom: indigo
colorTo: blue
sdk: docker
app_port: 7860
pinned: false
short_description: Cited answers from Nifty IT companies' annual reports
---

# FinSight

Ask about the FY2024-FY2026 annual reports of the 10 Nifty IT companies. Every number comes from
the reports' financial tables and every claim cites its page. Bring your own free Groq and Gemini
API keys (entered in the sidebar, used only for your session). No investment advice.

Source: https://github.com/vivek-sharma-simform/RAG-AI-Chatbot
"""


def setting(name: str) -> str:
    value = os.environ.get(name) or dotenv_values(".env").get(name)
    if not value:
        raise SystemExit(f"{name} is not set (environment or .env)")
    return value


def image_files() -> list[str]:
    """Tracked files the .dockerignore allow-list lets into the image."""
    allowed, blocked = [], []
    for line in Path(".dockerignore").read_text().splitlines():
        line = line.strip()
        if line.startswith("!"):
            allowed.append(line[1:])
        elif line and not line.startswith("#") and line != "*":
            blocked.append(line.removeprefix("**/"))
    tracked = subprocess.run([GIT, "ls-files"], capture_output=True, text=True, check=True)  # noqa: S603
    files = []
    for path in tracked.stdout.splitlines():
        parts = Path(path).parts
        if any(fnmatch.fnmatch(p, b) for p in parts for b in blocked):
            continue
        if any(path == a or (a.endswith("/") and path.startswith(a)) for a in allowed):
            files.append(path)
    return files


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--code", action="store_true", help="upload code only, keep settings")
    args = parser.parse_args()
    user = setting("HF_USERNAME")
    api = HfApi(token=setting("HF_TOKEN"))
    repo = f"{user}/{SPACE}"
    api.create_repo(repo, repo_type="space", space_sdk="docker", exist_ok=True)

    if not args.code:
        data = f"https://huggingface.co/datasets/{user}/{DATASET}/resolve/main"
        # The checksum Qdrant verifies on restore, read from the dataset so it matches the file.
        info = api.get_paths_info(f"{user}/{DATASET}", [SNAPSHOT], repo_type="dataset")[0]
        sha256 = getattr(getattr(info, "lfs", None), "sha256", None)
        if not sha256:
            raise SystemExit(f"{SNAPSHOT} is missing from the dataset {user}/{DATASET}")
        for key, value in {
            "DATABASE_URL_READONLY": setting("NEON_DATABASE_URL_READONLY"),
            "LANGFUSE_PUBLIC_KEY": setting("LANGFUSE_CLOUD_PUBLIC_KEY"),
            "LANGFUSE_SECRET_KEY": setting("LANGFUSE_CLOUD_SECRET_KEY"),
        }.items():
            api.add_space_secret(repo, key, value)
        for key, value in {
            "LANGFUSE_HOST": setting("LANGFUSE_CLOUD_HOST"),
            "QDRANT_SNAPSHOT_URL": f"{data}/{SNAPSHOT}",
            "QDRANT_SNAPSHOT_SHA256": sha256,
            "SOURCES_URL": f"{data}/pdfs",
        }.items():
            api.add_space_variable(repo, key, value)

    files = image_files()
    keep = {*files, "Dockerfile", "README.md", ".gitattributes"}
    stale = [f for f in api.list_repo_files(repo, repo_type="space") if f not in keep]
    ops: list[CommitOperationAdd | CommitOperationDelete] = [
        CommitOperationDelete(path_in_repo=f) for f in stale
    ]
    ops += [CommitOperationAdd(path_in_repo=f, path_or_fileobj=f) for f in files]
    ops += [
        CommitOperationAdd(path_in_repo="Dockerfile", path_or_fileobj=DOCKERFILE),
        CommitOperationAdd(path_in_repo="README.md", path_or_fileobj=README.encode()),
    ]
    sha = subprocess.run([GIT, "rev-parse", "--short", "HEAD"], capture_output=True, text=True)  # noqa: S603
    api.create_commit(repo, ops, repo_type="space", commit_message=f"Deploy {sha.stdout.strip()}")
    print(f"uploaded {len(files)} files to https://huggingface.co/spaces/{repo}")


if __name__ == "__main__":
    main()
