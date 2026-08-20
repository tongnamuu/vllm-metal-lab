#!/bin/bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
RESULT_A="$PROJECT_ROOT/logs/conversation-a.json"
RESULT_B="$PROJECT_ROOT/logs/conversation-b.json"

mkdir -p "$PROJECT_ROOT/logs"

curl -fsS http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "mlx-community/Qwen3.5-9B-MLX-4bit",
    "messages": [
      {"role": "system", "content": "당신은 대화 A의 도우미입니다."},
      {"role": "user", "content": "내 이름은 철수야. 기억해줘."},
      {"role": "assistant", "content": "알겠습니다. 이름은 철수입니다."},
      {"role": "user", "content": "내 이름이 뭐지? 한 단어로 답해줘."}
    ],
    "chat_template_kwargs": {"enable_thinking": false},
    "temperature": 0,
    "max_tokens": 32
  }' > "$RESULT_A" &
PID_A=$!

curl -fsS http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "mlx-community/Qwen3.5-9B-MLX-4bit",
    "messages": [
      {"role": "system", "content": "당신은 대화 B의 도우미입니다."},
      {"role": "user", "content": "내 이름은 영희야. 기억해줘."},
      {"role": "assistant", "content": "알겠습니다. 이름은 영희입니다."},
      {"role": "user", "content": "내 이름이 뭐지? 한 단어로 답해줘."}
    ],
    "chat_template_kwargs": {"enable_thinking": false},
    "temperature": 0,
    "max_tokens": 32
  }' > "$RESULT_B" &
PID_B=$!

wait "$PID_A"
wait "$PID_B"

"$PROJECT_ROOT/.venv/bin/python" - "$RESULT_A" "$RESULT_B" <<'PY'
import json
import sys

for label, path in zip(("대화 A", "대화 B"), sys.argv[1:]):
    with open(path, encoding="utf-8") as response_file:
        response = json.load(response_file)
    content = response["choices"][0]["message"]["content"]
    usage = response["usage"]
    print(f"{label}: {content} (총 {usage['total_tokens']}토큰)")
PY

