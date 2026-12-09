"""Step 6: a step reruns only when its output is missing or older than its input."""

import os
from pathlib import Path

from ingestion.run import stale


def test_stale(tmp_path: Path) -> None:
    src, out = tmp_path / "a.pdf", tmp_path / "a.json"
    src.write_text("pdf")
    assert stale(out, src)  # missing

    out.write_text("json")
    os.utime(src, (1_000, 1_000))
    os.utime(out, (2_000, 2_000))
    assert not stale(out, src)  # newer than its input

    os.utime(src, (3_000, 3_000))
    assert stale(out, src)  # input replaced after the output was made
