"""Tests never send traces: tracing is off unless a test turns it on."""

import os

os.environ["LANGFUSE_TRACING"] = "false"
