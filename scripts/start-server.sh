#!/bin/bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HF_HOME="$PROJECT_ROOT/.cache/huggingface"
export HF_HUB_DISABLE_XET=1
export UV_CACHE_DIR="$PROJECT_ROOT/.cache/uv"

source "$PROJECT_ROOT/.venv/bin/activate"

exec vllm serve mlx-community/Qwen3.5-9B-MLX-4bit \
  --host 127.0.0.1 \
  --port 8000 \
  --gpu-memory-utilization 0.70 \
  --max-model-len 8192 \
  --max-num-seqs 2 \
  --language-model-only \
  --reasoning-parser qwen3
