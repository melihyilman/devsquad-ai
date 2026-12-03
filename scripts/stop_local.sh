#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DATA_DIR="$ROOT_DIR/.devsquad_data"

for svc in backend frontend; do
  PID_FILE="$DATA_DIR/${svc}.pid"
  if [ -f "$PID_FILE" ]; then
    PID="$(cat "$PID_FILE")"
    if kill -0 "$PID" 2>/dev/null; then
      echo "[DevSquad] Stopping $svc (PID $PID)..."
      kill "$PID" 2>/dev/null || true
    fi
    rm -f "$PID_FILE"
  fi
done

# Also clean up any stray uvicorn/vite listeners on 8000/5173
lsof -ti :8000 | xargs kill 2>/dev/null || true
lsof -ti :5173 | xargs kill 2>/dev/null || true
echo "[DevSquad] Local backend and frontend stopped."
