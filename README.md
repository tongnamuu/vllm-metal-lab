# Qwen3.5 9B + vLLM-Metal Lab

Apple Silicon Mac에서 `Qwen3.5-9B` 모델을 vLLM 호환 API 서버로 실행하는 프로젝트입니다.

이 프로젝트는 다음 환경에서 실제 동작을 확인했습니다.

- Apple Silicon arm64, macOS 15.7.9
- Mac mini M4 Pro, 통합 메모리 24GB
- vLLM 0.27.1
- vLLM-Metal 0.3.0 개발 릴리스
- `mlx-community/Qwen3.5-9B-MLX-4bit`

## 주요 설정

| 항목 | 값 |
| --- | --- |
| 모델 | `mlx-community/Qwen3.5-9B-MLX-4bit` |
| 모델 형식 | Apple Silicon용 MLX 4-bit |
| 모델 파일 크기 | 약 5.6GB |
| 최대 컨텍스트 | 8,192토큰 |
| 최대 동시 요청 | 2개 |
| Metal 메모리 사용률 | 70% |
| API 주소 | `http://127.0.0.1:8000` |
| Swagger UI | `http://127.0.0.1:8000/docs` |

## 1. 사전 요구사항

- Apple Silicon Mac: M1, M2, M3, M4 이상
- macOS 15 이상
- 통합 메모리 24GB 권장
- 약 10GB 이상의 여유 저장공간
- `git`, `curl`, `uv`

CPU 아키텍처를 확인합니다.

```bash
uname -m
```

결과가 `arm64`여야 합니다.

### uv 설치

Homebrew가 있다면 다음 명령을 권장합니다.

```bash
brew install uv
```

또는 uv 공식 설치 스크립트를 사용할 수 있습니다.

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

설치를 확인합니다.

```bash
uv --version
```

## 2. 프로젝트 내려받기

```bash
git clone https://github.com/tongnamuu/vllm-metal-lab.git
cd vllm-metal-lab
```

## 3. 실행 환경 설치

```bash
./scripts/setup.sh
```

이 스크립트는 다음 작업을 수행합니다.

1. 프로젝트 내부에 Python 3.12 arm64 가상환경을 생성합니다.
2. macOS arm64용 vLLM 0.27.1을 설치합니다.
3. 최신 vLLM-Metal 릴리스를 설치합니다.
4. vLLM과 Metal 플러그인이 정상 활성화되는지 확인합니다.

가상환경은 프로젝트의 `.venv`에 생성됩니다.

## 4. 모델 다운로드

```bash
./scripts/download-model.sh
```

모델은 프로젝트의 `.cache/huggingface`에 저장됩니다. 처음 한 번만 약 5.6GB를 다운로드하며, 이후 실행에서는 캐시된 모델을 사용합니다.

다운로드 스크립트는 일부 Mac에서 정체되는 Hugging Face Xet 전송을 끄고 일반 HTTPS 다운로드를 사용합니다.

## 5. 모델과 API 웹 서버 실행

```bash
./scripts/start-server.sh
```

다음 로그가 나타나면 준비가 끝난 것입니다.

```text
Application startup complete.
API server: HTTP server started
```

이 명령 하나가 Qwen 모델과 vLLM API 서버, Swagger 웹 페이지를 함께 실행합니다.

### 웹 브라우저에서 Swagger 열기

```bash
open http://127.0.0.1:8000/docs
```

또는 브라우저 주소창에 다음 주소를 입력합니다.

```text
http://127.0.0.1:8000/docs
```

일반 대화에는 Swagger의 다음 API만 사용하면 됩니다.

```text
POST /v1/chat/completions
```

## 6. API 동작 확인

서버가 실행 중인 상태에서 새로운 터미널을 열고 프로젝트 디렉터리로 이동합니다.

```bash
cd vllm-metal-lab
```

### 서버 상태 확인

```bash
curl -i http://127.0.0.1:8000/health
```

`HTTP/1.1 200 OK`가 반환되면 정상입니다. `/health` 응답 본문은 비어 있을 수 있습니다.

### 로드된 모델 확인

```bash
curl http://127.0.0.1:8000/v1/models
```

### 기본 채팅 테스트

```bash
./scripts/test-api.sh
```

직접 요청하려면 다음 명령을 사용합니다.

```bash
curl http://127.0.0.1:8000/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "mlx-community/Qwen3.5-9B-MLX-4bit",
    "messages": [
      {
        "role": "user",
        "content": "맥에서 vLLM을 사용하는 장점을 설명해줘."
      }
    ],
    "chat_template_kwargs": {
      "enable_thinking": false
    },
    "temperature": 0.7,
    "max_tokens": 256
  }'
```

### Swagger 요청 본문

Swagger에서 `POST /v1/chat/completions`를 펼치고 `Try it out`을 누른 뒤 다음 JSON을 입력합니다.

```json
{
  "model": "mlx-community/Qwen3.5-9B-MLX-4bit",
  "messages": [
    {
      "role": "user",
      "content": "한 문장으로 자기소개해줘."
    }
  ],
  "chat_template_kwargs": {
    "enable_thinking": false
  },
  "temperature": 0.2,
  "max_tokens": 128
}
```

## 7. 두 대화 동시 처리

서로 다른 두 대화를 동시에 보내는 테스트입니다.

```bash
./scripts/test-concurrency.sh
```

실제 테스트 결과:

```text
대화 A: 철수
대화 B: 영희
전체 처리 시간: 약 1.31초
```

현재 서버는 `--max-num-seqs 2`로 실행되므로 두 요청을 동시에 처리합니다. 그 이상의 요청은 대기열에서 순서를 기다립니다.

vLLM은 요청을 동시에 처리하지만 사용자별 대화 기록을 자동 저장하지는 않습니다. 애플리케이션에서 사용자 또는 `conversation_id`별 `messages` 배열을 관리하고 매 요청에 포함해야 합니다.

```text
사용자 A → messages_A → vLLM
사용자 B → messages_B → vLLM
```

## 8. 사고 모드 설정

빠른 일반 응답에는 사고 모드를 끄는 것을 권장합니다.

```json
"chat_template_kwargs": {
  "enable_thinking": false
}
```

사고 과정을 사용하려면 `enable_thinking`을 `true`로 바꾸거나 `chat_template_kwargs`를 제거합니다. 사고 모드는 더 많은 토큰과 시간을 사용할 수 있으므로 `max_tokens`도 충분히 크게 설정해야 합니다.

## 9. 서버 종료와 재실행

서버를 실행한 터미널에서 `Control-C`를 누르면 종료됩니다.

환경 설치와 모델 다운로드가 끝난 뒤에는 다음 명령만으로 다시 실행할 수 있습니다.

```bash
./scripts/start-server.sh
```

## 10. 스크립트 목록

| 스크립트 | 역할 |
| --- | --- |
| `scripts/setup.sh` | Python 3.12, vLLM, vLLM-Metal 설치 |
| `scripts/download-model.sh` | Qwen3.5-9B MLX 4-bit 다운로드 |
| `scripts/start-server.sh` | 모델과 OpenAI 호환 API 서버 실행 |
| `scripts/test-api.sh` | 단일 채팅 API 테스트 |
| `scripts/test-concurrency.sh` | 서로 다른 두 대화의 동시 처리 테스트 |

## 11. 스크립트 없이 직접 서버 실행

가상환경과 모델이 이미 설치되어 있다면 다음 명령으로 동일한 서버를 직접 실행할 수 있습니다.

```bash
source .venv/bin/activate
export HF_HOME="$PWD/.cache/huggingface"
export HF_HUB_DISABLE_XET=1
export UV_CACHE_DIR="$PWD/.cache/uv"

vllm serve mlx-community/Qwen3.5-9B-MLX-4bit \
  --host 127.0.0.1 \
  --port 8000 \
  --gpu-memory-utilization 0.70 \
  --max-model-len 8192 \
  --max-num-seqs 2 \
  --language-model-only \
  --reasoning-parser qwen3
```

## 12. 문제 해결

### `Connection refused`

서버가 실행 중인지 확인하고 `Application startup complete` 로그가 나타날 때까지 기다립니다.

```bash
curl -i http://127.0.0.1:8000/health
```

### 8000번 포트가 이미 사용 중인 경우

```bash
lsof -nP -iTCP:8000 -sTCP:LISTEN
```

기존 서버를 종료하거나 `scripts/start-server.sh`의 `--port 8000`을 다른 포트로 변경합니다.

### 메모리가 부족한 경우

다른 메모리 사용량이 큰 앱을 종료합니다. 그래도 부족하면 `scripts/start-server.sh`에서 다음 값을 낮춥니다.

```text
--gpu-memory-utilization 0.60
--max-model-len 4096
--max-num-seqs 1
```

### 응답의 `content`가 비어 있는 경우

사고 모드가 `max_tokens`를 모두 사용했을 가능성이 있습니다. 요청에 다음 값을 넣습니다.

```json
"chat_template_kwargs": {
  "enable_thinking": false
}
```

### 모델 다운로드가 느리거나 멈추는 경우

반드시 프로젝트의 다운로드 스크립트를 사용합니다.

```bash
./scripts/download-model.sh
```

### Python 아키텍처 오류

```bash
.venv/bin/python -c 'import platform; print(platform.machine())'
```

결과가 `arm64`인지 확인합니다. `setup.sh`는 프로젝트 내부에 호환되는 Python 3.12 환경을 자동 생성합니다.

## 검증 결과

- 모델 메모리: 약 5.04GB
- KV 캐시: 약 5.67GB
- 최대 8,192토큰 요청 동시 처리 설정: 2개
- 기본 채팅 테스트: 31토큰, 약 1.4초
- 동시 대화 테스트: 철수/영희 대화 분리 성공, 약 1.31초
- `/health`, `/v1/models`, `/v1/chat/completions`: 정상 응답 확인

가상환경과 모든 모델·설치 캐시는 프로젝트 디렉터리 안에 저장됩니다.
