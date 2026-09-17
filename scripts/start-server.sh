#!/bin/bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HF_HOME="$PROJECT_ROOT/.cache/huggingface"
export HF_HUB_DISABLE_XET=1
export UV_CACHE_DIR="$PROJECT_ROOT/.cache/uv"

source "$PROJECT_ROOT/.venv/bin/activate"

GPU_MEMORY_UTILIZATION="${GPU_MEMORY_UTILIZATION:-0.55}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-8192}"
MAX_NUM_SEQS="${MAX_NUM_SEQS:-2}"

exec vllm serve mlx-community/Qwen3.5-9B-MLX-4bit \
  --host 127.0.0.1 \
  --port 8000 \
  --gpu-memory-utilization "$GPU_MEMORY_UTILIZATION" \
  --max-model-len "$MAX_MODEL_LEN" \
  --max-num-seqs "$MAX_NUM_SEQS" \
  --language-model-only \
  --reasoning-parser qwen3
