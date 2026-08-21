#!/bin/bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

source "$PROJECT_ROOT/.venv/bin/activate"

exec uvicorn gateway.main:app \
  --host "${GATEWAY_HOST:-127.0.0.1}" \
  --port "${GATEWAY_PORT:-8080}"
