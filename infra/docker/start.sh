#!/bin/sh
# One container, all processes, for hosts that run a single container and expose one port
# (Hugging Face Spaces):
#   - with QDRANT_SNAPSHOT_URL set: Qdrant on localhost, loaded from that snapshot
#   - the API on localhost:8000
#   - the UI on $PORT (default 7860)
# Internal ports can move (API_PORT, QDRANT__SERVICE__HTTP_PORT/GRPC_PORT) to run it with host
# networking next to a local stack.
set -e
API_PORT="${API_PORT:-8000}"
export API_URL="http://127.0.0.1:$API_PORT"
if [ -n "$QDRANT_SNAPSHOT_URL" ]; then
  qdrant > /tmp/qdrant.log 2>&1 &
  export QDRANT_URL="http://127.0.0.1:${QDRANT__SERVICE__HTTP_PORT:-6333}" QDRANT_API_KEY=
  python -m scripts.qdrant_snapshot restore
fi
uvicorn api.main:app --host 127.0.0.1 --port "$API_PORT" &
exec streamlit run ui/app.py --server.address 0.0.0.0 --server.port "${PORT:-7860}" \
  --server.headless true --browser.gatherUsageStats false
