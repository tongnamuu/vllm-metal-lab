#!/bin/bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_ROOT"

if [[ -f .env ]]; then
  set -a
  source .env
  set +a
fi

docker compose up -d mongodb

for attempt in $(seq 1 90); do
  status="$(docker inspect --format='{{.State.Health.Status}}' vllm-metal-lab-mongodb 2>/dev/null || true)"
  if [[ "$status" == "healthy" ]]; then
    docker compose exec -T mongodb mongosh \
      --quiet \
      --username "${MONGO_ROOT_USERNAME:-vllm}" \
      --password "${MONGO_ROOT_PASSWORD:-vllm-local}" \
      --authenticationDatabase admin \
      --eval 'db.version()'
    exit 0
  fi
  sleep 2
done

docker compose logs mongodb
echo "MongoDB did not become healthy in time." >&2
exit 1
