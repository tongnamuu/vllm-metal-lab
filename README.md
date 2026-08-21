# Qwen3.5 9B + vLLM Metal + MongoDB 8

Apple Silicon Mac에서 Qwen3.5 9B를 vLLM 호환 서버로 실행하고, MongoDB 8 Community에 사용자별 대화 기록을 영구 저장하는 로컬 실습 프로젝트입니다.

오래된 대화는 자동으로 요약해 모델에 전달하는 문맥 크기를 제한합니다. 원문은 삭제하지 않고 MongoDB에 계속 보존합니다.

다음 환경에서 실제 동작을 확인했습니다.

- Apple Silicon arm64, macOS 15.7.9
- Mac mini M4 Pro, 통합 메모리 24GB
- MongoDB Community 8.0.28 (`mongo:8.0.28-noble`)
- vLLM 0.27.1, vLLM-Metal 0.3.0 개발 릴리스
- `mlx-community/Qwen3.5-9B-MLX-4bit`

## 구성

```text
클라이언트
    │ POST /api/chat (user_id + conversation_id)
    ▼
대화 게이트웨이 :8080
    ├─ MongoDB 8 :27017 ─ 사용자, 대화, 전체 메시지, 압축 요약
    └─ vLLM Metal :8000 ─ 요약 + 최근 메시지로 Qwen 응답 생성
```

| 항목 | 기본값 |
| --- | --- |
| 모델 | `mlx-community/Qwen3.5-9B-MLX-4bit` |
| 모델 형식 | Apple Silicon용 MLX 4-bit |
| 모델 파일 크기 | 약 5.6GB |
| 최대 컨텍스트 | 8,192토큰 |
| 최대 동시 추론 | 2개 |
| Metal 메모리 사용률 | 55% |
| vLLM API | `http://127.0.0.1:8000` |
| 대화 API | `http://127.0.0.1:8080` |
| 대화 API Swagger | `http://127.0.0.1:8080/docs` |

## 메모리 처리 방식

이 프로젝트의 “메모리”는 두 종류입니다.

1. 실행 메모리: 모델 가중치와 KV 캐시는 Mac 통합 메모리를 사용합니다. `start-server.sh`는 24GB Mac을 고려해 Metal 사용률을 55%로 제한합니다.
2. 대화 메모리: 사용자, 대화, 메시지 원문, 요약은 MongoDB 볼륨에 저장되므로 애플리케이션을 내려도 유지됩니다.

각 요청은 반드시 `user_id`와 `conversation_id`를 함께 사용합니다. 서로 다른 사용자의 기록은 섞이지 않으며, 같은 대화에 동시에 들어온 요청은 순서가 꼬이지 않도록 잠금 처리됩니다. 서로 다른 대화는 vLLM의 동시 처리 범위 안에서 병렬로 처리됩니다.

기본 압축 정책은 다음과 같습니다.

- 활성 메시지가 20개에 도달하면 가장 오래된 12개를 요약합니다.
- 최근 메시지 8개는 원문 그대로 모델 문맥에 둡니다.
- 다음 요청부터는 `누적 요약 + 최근 활성 메시지`만 모델에 전달합니다.
- 압축된 원문에도 표시만 추가하며 MongoDB에서 삭제하지 않습니다.
- 요약 생성이 실패해도 일반 채팅 응답은 반환하고 다음 요청에서 다시 시도합니다.

임계값은 `.env`에서 변경할 수 있습니다.

```dotenv
COMPACTION_TRIGGER_MESSAGES=20
COMPACTION_BATCH_MESSAGES=12
COMPACTION_KEEP_RECENT_MESSAGES=8
CONTEXT_MAX_MESSAGES=24
```

## 1. 사전 요구사항

- Apple Silicon Mac(M1 이상), macOS 15 이상
- 통합 메모리 24GB 권장
- 모델과 컨테이너용 여유 저장공간 10GB 이상
- Git, curl, uv
- Docker Desktop(MongoDB 8 실행용)

아키텍처가 `arm64`인지 확인합니다.

```bash
uname -m
```

uv가 없다면 설치합니다.

```bash
brew install uv
```

## 2. 설치

```bash
git clone https://github.com/tongnamuu/vllm-metal-lab.git
cd vllm-metal-lab
./scripts/setup.sh
./scripts/download-model.sh
cp .env.example .env
```

`setup.sh`는 프로젝트의 `.venv`에 Python 3.12, vLLM, vLLM-Metal, FastAPI, 비동기 PyMongo 드라이버를 설치합니다. 모델은 `.cache/huggingface`에 저장됩니다.

`.env.example`의 MongoDB 계정은 로컬 실습용입니다. 외부에 공개하는 환경에서는 반드시 비밀번호를 변경하고 27017/8000/8080 포트를 직접 인터넷에 노출하지 마세요.

## 3. 전체 실행

Docker Desktop을 먼저 실행한 다음 터미널 세 개에서 아래 명령을 하나씩 실행합니다.

### 터미널 1: MongoDB 8

```bash
./scripts/start-mongodb.sh
```

정상이면 `8.0.28`이 출력됩니다. 데이터는 Docker의 `mongodb_data` 볼륨에 영구 저장됩니다.

### 터미널 2: Qwen 모델과 vLLM

```bash
./scripts/start-server.sh
```

다음 로그가 나타날 때까지 기다립니다.

```text
Application startup complete.
API server: HTTP server started
```

### 터미널 3: 사용자별 대화 API와 Swagger

```bash
./scripts/start-gateway.sh
```

브라우저에서 다음 주소를 엽니다.

```bash
open http://127.0.0.1:8080/docs
```

일반적인 사용자 대화에는 vLLM의 복잡한 Swagger 대신 8080번 대화 API를 사용하면 됩니다.

## 4. 상태 확인

```bash
curl http://127.0.0.1:8080/health
```

정상 예시:

```json
{
  "status": "ok",
  "mongodb": {"status": "ok", "version": "8.0.28"},
  "vllm": {"status": "ok"},
  "memory": {
    "compaction_trigger_messages": 20,
    "compaction_batch_messages": 12,
    "compaction_keep_recent_messages": 8,
    "context_max_messages": 24
  }
}
```

`status`가 `degraded`이면 MongoDB와 게이트웨이는 실행 중이지만 vLLM 모델 서버가 준비되지 않은 상태입니다.

## 5. Swagger에서 실제 대화하기

8080번 Swagger에서 아래 세 API만 순서대로 실행하면 됩니다.

### 1) 사용자 생성

`POST /api/users`

```json
{
  "display_name": "철수"
}
```

응답의 `user_id`를 복사합니다.

### 2) 대화 생성

`POST /api/users/{user_id}/conversations`

경로의 `{user_id}`에 앞에서 받은 값을 넣고 다음 본문을 전송합니다.

```json
{
  "title": "첫 번째 대화"
}
```

응답의 `conversation_id`를 복사합니다.

### 3) 채팅

`POST /api/chat`

```json
{
  "user_id": "앞에서 받은 user_id",
  "conversation_id": "앞에서 받은 conversation_id",
  "message": "내 이름은 철수야. 기억해줘.",
  "enable_thinking": false,
  "temperature": 0.2,
  "max_tokens": 256
}
```

같은 ID로 다시 `내 이름이 뭐지?`라고 보내면 MongoDB 기록을 읽어 답합니다.

## 6. curl로 대화하기

### 사용자와 대화 생성

```bash
curl -X POST http://127.0.0.1:8080/api/users \
  -H 'Content-Type: application/json' \
  -d '{"display_name":"철수"}'
```

```bash
curl -X POST http://127.0.0.1:8080/api/users/여기에_USER_ID/conversations \
  -H 'Content-Type: application/json' \
  -d '{"title":"첫 번째 대화"}'
```

### 메시지 전송

```bash
curl -X POST http://127.0.0.1:8080/api/chat \
  -H 'Content-Type: application/json' \
  -d '{
    "user_id": "여기에_USER_ID",
    "conversation_id": "여기에_CONVERSATION_ID",
    "message": "내 이름이 뭐지?",
    "enable_thinking": false,
    "temperature": 0.2,
    "max_tokens": 256
  }'
```

### 대화 상태와 요약 확인

```bash
curl http://127.0.0.1:8080/api/users/여기에_USER_ID/conversations/여기에_CONVERSATION_ID
```

`summary`, `summary_version`, `message_count`, `active_message_count`를 확인할 수 있습니다.

### 전체 원문 확인

```bash
curl 'http://127.0.0.1:8080/api/users/여기에_USER_ID/conversations/여기에_CONVERSATION_ID/messages?include_compacted=true'
```

각 메시지의 `compacted` 값으로 이미 요약된 원문인지 확인할 수 있습니다. `include_compacted=false`를 사용하면 현재 모델 문맥에 남아 있는 메시지만 반환합니다.

## 7. 사용자 분리와 압축 자동 테스트

MongoDB, vLLM, 게이트웨이를 모두 실행한 상태에서 다음 명령을 실행합니다.

```bash
./scripts/test-memory-api.py
```

기본값 20개보다 빠르게 압축을 확인하려면 게이트웨이를 다음처럼 실행합니다.

```bash
COMPACTION_TRIGGER_MESSAGES=4 \
COMPACTION_BATCH_MESSAGES=2 \
COMPACTION_KEEP_RECENT_MESSAGES=2 \
./scripts/start-gateway.sh
```

다른 터미널에서 테스트합니다.

```bash
./scripts/test-memory-api.py
```

실제 검증 결과:

```text
MongoDB: 8.0.28
vLLM: ok
사용자 A 기억: 철수
사용자 B 기억: 영희
압축 후 기억: 철수
압축 결과: summary_version=1 전체 메시지=4 활성 메시지=2
```

## 8. 종료와 데이터 관리

vLLM과 게이트웨이는 각각 실행한 터미널에서 `Control-C`로 종료합니다.

MongoDB만 종료합니다.

```bash
./scripts/stop-mongodb.sh
```

컨테이너를 종료해도 대화 기록은 Docker 볼륨에 남습니다. 다음 실행 시 그대로 이어집니다.

MongoDB 볼륨까지 삭제하면 모든 사용자와 대화 기록이 영구 삭제됩니다. 정말 초기화할 때만 실행하세요.

```bash
docker compose down --volumes
```

## 9. 스크립트 목록

| 스크립트 | 역할 |
| --- | --- |
| `scripts/setup.sh` | vLLM, vLLM-Metal, 대화 API 의존성 설치 |
| `scripts/download-model.sh` | Qwen3.5 9B MLX 4-bit 모델 다운로드 |
| `scripts/start-mongodb.sh` | MongoDB 8 시작, health와 버전 확인 |
| `scripts/stop-mongodb.sh` | MongoDB 종료, 데이터 볼륨 보존 |
| `scripts/start-server.sh` | Qwen 모델과 OpenAI 호환 vLLM API 시작 |
| `scripts/start-gateway.sh` | MongoDB 기반 사용자별 대화 API와 Swagger 시작 |
| `scripts/test-memory-api.py` | 두 사용자 기억 분리와 대화 압축 E2E 테스트 |
| `scripts/test-api.sh` | vLLM 단일 채팅 테스트 |
| `scripts/test-concurrency.sh` | vLLM 동시 추론 테스트 |

## 10. 환경 설정

전체 설정은 `.env.example`을 참고합니다. 모델 서버의 실행 메모리 설정은 명령 앞에 환경 변수로 덮어쓸 수 있습니다.

```bash
GPU_MEMORY_UTILIZATION=0.50 \
MAX_MODEL_LEN=4096 \
MAX_NUM_SEQS=1 \
./scripts/start-server.sh
```

24GB Mac의 기본값은 `0.55 / 8192 / 2`입니다. 메모리 부족이 발생하면 먼저 브라우저, IDE 등 큰 앱을 종료하고 위 값을 낮추세요. 동시 요청 수를 1로 낮추면 두 사용자가 대화할 수 없는 것이 아니라 추론 요청이 대기열에서 하나씩 처리됩니다.

## 11. 문제 해결

### Docker 자격 증명 단계에서 이미지 다운로드가 멈춤

Docker Desktop을 완전히 종료했다가 다시 실행한 뒤 아래 명령으로 공개 이미지를 먼저 받습니다.

```bash
docker pull mongo:8.0.28-noble
```

### `Connection refused`

아래 순서로 확인합니다.

```bash
docker compose ps
curl -i http://127.0.0.1:8000/health
curl http://127.0.0.1:8080/health
```

### 포트가 이미 사용 중임

```bash
lsof -nP -iTCP:27017 -sTCP:LISTEN
lsof -nP -iTCP:8000 -sTCP:LISTEN
lsof -nP -iTCP:8080 -sTCP:LISTEN
```

### 모델 응답의 `content`가 비어 있음

요청의 `enable_thinking`을 `false`로 두거나 `max_tokens`를 늘립니다.

### MongoDB 계정 변경 후 인증 실패

MongoDB 초기 계정은 볼륨을 처음 만들 때만 적용됩니다. 기존 볼륨을 유지하면서 `.env`의 계정만 바꾸면 일치하지 않습니다. 기존 계정을 사용하거나, 필요한 데이터를 백업한 뒤 볼륨을 초기화하세요.

## API 역할 정리

- 애플리케이션 대화: `http://127.0.0.1:8080/docs`의 `/api/*`
- 모델 자체 테스트: `http://127.0.0.1:8000/docs`의 `/v1/chat/completions`
- MongoDB는 직접 호출하지 않고 게이트웨이가 관리합니다.

가상환경, 모델 캐시, 로그는 프로젝트 내부에 저장되고 MongoDB 대화 데이터는 Docker 볼륨에 저장됩니다.
