#!/bin/bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VLLM_VERSION="0.27.1"
VLLM_WHEEL_URL="https://github.com/vllm-project/vllm/releases/download/v${VLLM_VERSION}/vllm-${VLLM_VERSION}%2Bcpu-cp312-cp312-macosx_11_0_arm64.whl"

if [[ "$(uname -m)" != "arm64" ]]; then
  echo "vLLM-Metal requires an arm64 Apple Silicon Mac." >&2
  exit 1
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required. Install it first: https://docs.astral.sh/uv/" >&2
  exit 1
fi

mkdir -p "$PROJECT_ROOT/.cache/uv" "$PROJECT_ROOT/.cache/huggingface" "$PROJECT_ROOT/logs"
export UV_CACHE_DIR="$PROJECT_ROOT/.cache/uv"
export HF_HOME="$PROJECT_ROOT/.cache/huggingface"

cd "$PROJECT_ROOT"
uv venv .venv --python 3.12 --seed
source .venv/bin/activate

uv pip install "$VLLM_WHEEL_URL"

VLLM_METAL_WHEEL_URL="$(
  curl -fsSL https://api.github.com/repos/vllm-project/vllm-metal/releases/latest |
    python3 -c 'import json, sys; data=json.load(sys.stdin); print(next(asset["browser_download_url"] for asset in data["assets"] if asset["name"].endswith(".whl")))'
)"

uv pip install "$VLLM_METAL_WHEEL_URL"
uv pip install -r "$PROJECT_ROOT/requirements-gateway.txt"

python -c 'import platform, pymongo, torch, transformers, vllm, vllm_metal; print("Python architecture:", platform.machine()); print("vLLM:", vllm.__version__); print("vLLM-Metal: installed"); print("PyMongo:", pymongo.version); print("PyTorch:", torch.__version__); print("Transformers:", transformers.__version__)'
