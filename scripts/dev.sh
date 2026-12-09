#!/usr/bin/env bash
# Start the reference stack: API on :8000, Vite on :5173.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${ROOT}/.venv/bin/python"

if [[ ! -x "$PY" ]]; then
  echo "creating backend virtualenv"
  python3 -m venv "${ROOT}/.venv"
  "${ROOT}/.venv/bin/pip" install -r "${ROOT}/backend/requirements.txt"
fi

if [[ ! -d "${ROOT}/frontend/node_modules" ]]; then
  echo "installing frontend dependencies"
  (cd "${ROOT}/frontend" && npm install)
fi

cleanup() {
  kill "${API_PID:-}" "${UI_PID:-}" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

(cd "${ROOT}/backend" && "${PY}" -m radguard.run) &
API_PID=$!

(cd "${ROOT}/frontend" && npm run dev -- --host 127.0.0.1) &
UI_PID=$!

echo "API  http://127.0.0.1:8000"
echo "UI   http://127.0.0.1:5173"
wait
