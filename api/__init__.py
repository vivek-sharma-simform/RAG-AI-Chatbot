"""FastAPI gateway. Set before anything imports LiteLLM: use its bundled price list instead of
downloading one at import time (core.llm does the same for every other entry point)."""

import os

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
