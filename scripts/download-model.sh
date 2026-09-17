#!/bin/bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export HF_HOME="$PROJECT_ROOT/.cache/huggingface"
export HF_HUB_DISABLE_XET=1

source "$PROJECT_ROOT/.venv/bin/activate"

hf download mlx-community/Qwen3.5-9B-MLX-4bit
hf download intfloat/multilingual-e5-small
