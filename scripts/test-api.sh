#!/bin/bash
set -euo pipefail

curl -fsS http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "mlx-community/Qwen3.5-9B-MLX-4bit",
    "messages": [
      {"role": "user", "content": "한 문장으로 자기소개해줘."}
    ],
    "chat_template_kwargs": {"enable_thinking": false},
    "temperature": 0.2,
    "max_tokens": 128
  }'
echo
