#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="$ROOT_DIR/.devsquad_data"
mkdir -p "$DATA_DIR/logs" "$DATA_DIR/workspaces" "$DATA_DIR/artifacts" "$DATA_DIR/qdrant"

if [ ! -f "$ROOT_DIR/.env" ]; then
  cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
fi

# 1. Ensure Ollama daemon is running if installed (for local embeddings / models)
if command -v ollama >/dev/null 2>&1; then
  if ! pgrep -x ollama >/dev/null 2>&1; then
    echo "[DevSquad] Starting local Ollama daemon..."
    NO_PROXY=localhost,127.0.0.1,::1 nohup ollama serve >"$DATA_DIR/logs/ollama.log" 2>&1 &
    sleep 2
  fi
fi

# 2. Apply Alembic database migrations
echo "[DevSquad] Running Alembic database migrations..."
(
  cd "$ROOT_DIR/backend"
  uv run alembic upgrade head
)

# 3. Start FastAPI Backend on :8000 (single process so embedded Qdrant file lock is clean)
if lsof -i :8000 >/dev/null 2>&1; then
  echo "[DevSquad] Port 8000 already active."
else
  echo "[DevSquad] Starting FastAPI Backend on http://localhost:8000 ..."
  (
    cd "$ROOT_DIR/backend"
    NO_PROXY=localhost,127.0.0.1,::1 nohup uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 \
      >"$DATA_DIR/logs/backend.log" 2>&1 &
    echo $! >"$DATA_DIR/backend.pid"
  )
fi

# 4. Start Vite React Frontend on :5173
if lsof -i :5173 >/dev/null 2>&1; then
  echo "[DevSquad] Port 5173 already active."
else
  echo "[DevSquad] Starting React Mission Control Dashboard on http://localhost:5173 ..."
  (
    cd "$ROOT_DIR/frontend"
    NO_PROXY=localhost,127.0.0.1,::1 nohup pnpm run dev --host 127.0.0.1 \
      >"$DATA_DIR/logs/frontend.log" 2>&1 &
    echo $! >"$DATA_DIR/frontend.pid"
  )
fi

echo "[DevSquad] Waiting for services to report healthy..."
for _ in $(seq 1 20); do
  if curl --noproxy '*' -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1 && \
     curl --noproxy '*' -fsS http://127.0.0.1:5173 >/dev/null 2>&1; then
    echo ""
    echo "✅ DevSquad AI is LIVE locally!"
    echo "   • Mission Control UI:  http://localhost:5173"
    echo "   • FastAPI & Swagger:   http://localhost:8000/docs"
    echo "   • Logs directory:      $DATA_DIR/logs/"
    exit 0
  fi
  sleep 1
done

echo "❌ Timed out waiting for services. Check $DATA_DIR/logs/"
exit 1
