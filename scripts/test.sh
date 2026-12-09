#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="${ROOT}/.venv/bin/python"

if [[ ! -x "$PY" ]]; then
  python3 -m venv "${ROOT}/.venv"
  "${ROOT}/.venv/bin/pip" install -r "${ROOT}/backend/requirements.txt"
fi

cd "${ROOT}/backend"
"${PY}" -m pytest -q

if [[ -d "${ROOT}/frontend/node_modules" ]]; then
  cd "${ROOT}/frontend"
  npm run build
fi
