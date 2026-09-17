# Qwen3.5 9B + vLLM Metal + MongoDB 8

Apple Silicon Mac에서 Qwen3.5 9B를 vLLM 호환 서버로 실행하고, MongoDB 8 Atlas Local의 Vector Search에 사용자별 대화 기록과 임베딩을 영구 저장하는 로컬 실습 프로젝트입니다. MongoDB와 검색 엔진은 Docker에서, 모델과 게이트웨이는 macOS에서 실행합니다.

현재 질문과 의미적으로 가까운 과거 메시지는 다른 대화에서도 검색합니다. 오래된 대화는 자동으로 요약해 모델 문맥 크기를 제한하며, 원문은 삭제하지 않고 MongoDB에 계속 보존합니다.

MongoDB와 Search를 **별도 Kubernetes Pod**로 실습하려면 [Docker Desktop Kubernetes 안내](docs/kubernetes-local.md)를 사용하세요. 기존 Compose 방식과 데이터·포트를 분리하며, 모델과 게이트웨이는 계속 macOS에서 실행합니다.

직접 개발 Kubernetes에 설치하려면 [개념·CRD·수동 설치 안내](docs/kubernetes-dev-guide.md)를 참고하세요. `mongod`/`mongot`, CRD/CR/Operator 차이, 관리자 권한, TLS와 계정, 전문·벡터 검색 테스트를 순서대로 설명합니다.

다음 환경에서 실제 동작을 확인했습니다.

- Apple Silicon arm64, macOS 15.7.9
- Mac mini M4 Pro, 통합 메모리 24GB
- MongoDB 8.3.4 + 로컬 Search (`mongodb/mongodb-atlas-local:8.3.4`)
- Docker Desktop 4.91.0 / Engine 29.8.0
- vLLM 0.27.1, vLLM-Metal 0.3.0 개발 릴리스
- `mlx-community/Qwen3.5-9B-MLX-4bit`
- `intfloat/multilingual-e5-small` 384차원 임베딩

## 구성

```text
클라이언트
    │ POST /api/chat (user_id + conversation_id)
    ▼
대화 게이트웨이 :8080
    ├─ 로컬 임베딩 ─ 질문과 메시지를 384차원 벡터로 변환
    ├─ MongoDB 8 :27017 ─ 원문, 벡터, 압축 요약, 사용자 필터 검색
    └─ vLLM Metal :8000 ─ 검색 기억 + 요약 + 최근 대화로 응답 생성
```

| 항목 | 기본값 |
| --- | --- |
| 모델 | `mlx-community/Qwen3.5-9B-MLX-4bit` |
| 모델 형식 | Apple Silicon용 MLX 4-bit |
| 모델 파일 크기 | 약 5.6GB |
| 최대 컨텍스트 | 8,192토큰 |
| 최대 동시 추론 | 2개 |
| Metal 메모리 사용률 | 55% |
| 임베딩 모델 | `intfloat/multilingual-e5-small` |
| Vector Search 결과 수 | 최대 5개, 최소 점수 0.72 |
| vLLM API | `http://127.0.0.1:8000` |
| 대화 API | `http://127.0.0.1:8080` |
| 대화 API Swagger | `http://127.0.0.1:8080/docs` |

## 메모리 처리 방식

이 프로젝트의 “메모리”는 다음처럼 처리합니다.

1. 실행 메모리: 모델 가중치와 KV 캐시는 Mac 통합 메모리를 사용합니다. `start-server.sh`는 24GB Mac을 고려해 Metal 사용률을 55%로 제한합니다.
2. 최근 대화: 현재 대화의 최근 메시지를 순서대로 Qwen 문맥에 넣습니다.
3. 압축 기억: 오래된 현재 대화는 누적 요약으로 압축합니다.
4. 장기 기억: 모든 완료 메시지를 로컬에서 임베딩하고 MongoDB `$vectorSearch`로 관련 과거 기록을 찾습니다.

벡터 검색은 `user_id`로 먼저 필터링하므로 다른 사용자의 기억은 검색 결과에 들어오지 않습니다. 각 채팅 요청은 `user_id`와 `conversation_id`를 함께 사용하며, 같은 대화의 동시 요청은 순서가 꼬이지 않도록 잠금 처리됩니다.

이것은 데이터 범위 분리이며 로그인/인증 기능은 아닙니다. 현재 클라이언트가 `user_id`를 직접 전달하므로 운영 환경에서는 인증된 사용자 ID를 서버에서 결정하도록 변경해야 합니다. 로컬 실습용으로만 사용하세요.

완료 상태와 현재 임베딩 모델도 검색 전에 필터링하며, 이미 최근 문맥에 포함된 메시지는 제외합니다. 검색 인덱스 반영은 비동기이므로 저장 직후에는 검색 결과가 잠시 비어 있을 수 있습니다. 검색/임베딩 실패 시 채팅은 요약과 최근 대화로 계속하고 `vector_search.error`에 오류를 표시합니다. 임베딩 누락분은 다음 게이트웨이 시작 시 다시 처리합니다.

채팅 문맥은 다음 순서로 구성됩니다.

```text
시스템 지침 + 현재 대화의 압축 요약 + 사용자별 Vector Search 결과 + 최근 메시지
```

기본 압축 정책은 다음과 같습니다.

- 활성 메시지가 20개에 도달하면 가장 오래된 12개를 요약합니다.
- 최근 메시지 8개는 원문 그대로 모델 문맥에 둡니다.
- 다음 요청부터는 `누적 요약 + 검색된 장기 기억 + 최근 활성 메시지`를 모델에 전달합니다.
- 압축된 원문에도 표시만 추가하며 MongoDB에서 삭제하지 않습니다.
- 요약 생성이 실패해도 일반 채팅 응답은 반환하고 다음 요청에서 다시 시도합니다.

임계값은 `.env`에서 변경할 수 있습니다.

```dotenv
COMPACTION_TRIGGER_MESSAGES=20
COMPACTION_BATCH_MESSAGES=12
COMPACTION_KEEP_RECENT_MESSAGES=8
CONTEXT_MAX_MESSAGES=24
VECTOR_SEARCH_LIMIT=5
VECTOR_SEARCH_MIN_SCORE=0.72
VECTOR_MEMORY_MAX_CHARS=1000
EMBEDDING_MODEL=intfloat/multilingual-e5-small
```

## 1. 사전 요구사항

- Apple Silicon Mac(M1 이상), macOS 15 이상
- 통합 메모리 24GB 권장
- 모델, 임베딩 및 컨테이너용 여유 저장공간 20GB 이상 권장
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

`setup.sh`는 프로젝트의 `.venv`에 Python 3.12, vLLM, vLLM-Metal, FastAPI, 비동기 PyMongo 드라이버를 설치합니다. `download-model.sh`는 Qwen 모델과 한국어를 지원하는 다국어 E5 임베딩 모델을 `.cache/huggingface`에 저장합니다.

`.env.example`의 MongoDB 계정은 로컬 실습용입니다. 외부에 공개하는 환경에서는 반드시 비밀번호를 변경하고 27017/8000/8080 포트를 직접 인터넷에 노출하지 마세요.

## 3. 전체 실행

Docker Desktop을 먼저 실행한 다음 터미널 세 개에서 아래 명령을 하나씩 실행합니다.

### 터미널 1: MongoDB 8

```bash
./scripts/start-mongodb.sh
```

정상이면 `8.3.4`가 출력됩니다. 이 이미지는 로컬 개발용 단일 노드 MongoDB와 `mongot` 검색 프로세스를 함께 실행하며 운영용 고가용성 배포가 아닙니다. 데이터베이스와 검색 인덱스는 각각 Docker 볼륨에 저장됩니다. 이미지 내장 상태 검사를 사용해 두 프로세스의 준비를 기다립니다. [MongoDB 공식 Compose 안내](https://www.mongodb.com/docs/atlas/cli/current/atlas-cli-docker-compose/)

이전 `mongo:8.0`의 `mongodb_data` 볼륨과 혼합하지 않도록 새 데이터는 `mongodb_atlas_data` 볼륨을 사용합니다. 기존 데이터를 유지하며 전환하려면 기존 서버에서 `mongodump`로 백업하고 새 서버에 `mongorestore`로 복원하세요. 기존 볼륨을 새 이미지의 `/data/db`에 직접 연결하지 마세요.

### 터미널 2: Qwen 모델과 vLLM

```bash
./scripts/start-server.sh
```

다음 로그가 나타날 때까지 기다립니다.

```text
Application startup complete.
API server: HTTP server started
```

### 터미널 3: 사용자별 대화·Vector Search API와 Swagger

```bash
./scripts/start-gateway.sh
```

브라우저에서 다음 주소를 엽니다.

```bash
open http://127.0.0.1:8080/docs
```

일반적인 사용자 대화에는 vLLM의 복잡한 Swagger 대신 8080번 대화 API를 사용하면 됩니다.

8080이 다른 앱에서 사용 중이면 포트를 바꿉니다. 이 경우 아래 테스트에도 같은 주소를 전달하세요.

```bash
GATEWAY_PORT=18080 ./scripts/start-gateway.sh
open http://127.0.0.1:18080/docs
GATEWAY_BASE_URL=http://127.0.0.1:18080 .venv/bin/python scripts/test-memory-api.py
```

## 4. 상태 확인

```bash
curl http://127.0.0.1:8080/health
```

정상 예시:

```json
{
  "status": "ok",
  "mongodb": {"status": "ok", "version": "8.3.4"},
  "vllm": {"status": "ok"},
  "vector_search": {
    "status": "ready",
    "index": "message-memory-vector",
    "embedding_model": "intfloat/multilingual-e5-small",
    "dimensions": 384,
    "backfilled_messages": 0
  },
  "memory": {
    "compaction_trigger_messages": 20,
    "compaction_batch_messages": 12,
    "compaction_keep_recent_messages": 8,
    "context_max_messages": 24
  }
}
```

`vector_search.status`가 `ready`이고 최상위 `status`가 `ok`이면 전체 기능이 준비된 상태입니다. 최상위 값이 `degraded`이면 MongoDB, vLLM 또는 검색 인덱스가 준비되지 않은 상태이므로 각 항목을 확인하세요.

## 5. Swagger에서 실제 대화하기

8080번 Swagger에서 사용자 생성, 대화 생성, 채팅 API를 순서대로 실행하면 됩니다. 별도의 검색 API로 Vector Search 결과만 확인할 수도 있습니다.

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

같은 ID로 다시 `내 이름이 뭐지?`라고 보내면 MongoDB 기록을 읽어 답합니다. 같은 사용자의 새로운 대화를 만들어 질문해도 관련 기록을 Vector Search로 찾아냅니다.

### 4) 장기 기억 직접 검색

`POST /api/users/{user_id}/memory/search`

```json
{
  "query": "내가 좋아하는 음료",
  "limit": 5
}
```

응답에는 의미적으로 가까운 메시지와 `score`가 포함됩니다. 검색 범위는 해당 `user_id`로 제한됩니다.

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

각 메시지의 `compacted` 값으로 이미 요약된 원문인지, `embedded` 값으로 Vector Search 대상인지 확인할 수 있습니다. `include_compacted=false`를 사용하면 현재 모델 문맥에 남아 있는 메시지만 반환합니다.

### Vector Search 직접 확인

```bash
curl -X POST http://127.0.0.1:8080/api/users/여기에_USER_ID/memory/search \
  -H 'Content-Type: application/json' \
  -d '{"query":"내가 좋아한다고 말한 음료","limit":5}'
```

## 7. 사용자 분리, Vector Search, 압축 자동 테스트

MongoDB, vLLM, 게이트웨이를 모두 실행한 상태에서 다음 명령을 실행합니다.

```bash
.venv/bin/python scripts/test-memory-api.py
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
.venv/bin/python scripts/test-memory-api.py
```

테스트는 사용자 A/B의 기억 격리, 다른 대화의 의미 검색, 압축 후 회상을 차례로 검증합니다. 정상 출력 예시는 다음과 같습니다.

```text
MongoDB: 8.3.4
vLLM: ok
Vector Search: ready
사용자 A 기억: 철수
사용자 B 기억: 영희
다른 대화의 벡터 기억: 유자차
압축 후 기억: 철수
압축 결과: summary_version=1 전체 메시지=4 활성 메시지=2
```

2026-09-17 실제 MongoDB와 Qwen 모델로 위 시나리오를 통과했습니다. MongoDB 재시작 후에도 사용자 2명·대화 3개·메시지 12개와 검색 인덱스가 유지되는 것을 확인했습니다. 테스트용 사용자/대화가 생성되며 기존 데이터는 삭제하지 않습니다.

단위 테스트 및 모델 서버 없이 실행하는 실제 Vector Search 통합 테스트:

```bash
.venv/bin/python -m unittest discover -s tests -v
RUN_MONGODB_VECTOR_TESTS=1 .venv/bin/python -m unittest discover -s tests -v
```

두 번째 명령은 MongoDB와 로컬 E5 모델을 사용해 임베딩 자동 생성, 사용자/모델/상태 필터, 최근 메시지 제외 및 압축 원문 검색을 확인합니다. 별도 임시 DB를 만들고 테스트 후 해당 DB만 삭제합니다.

## 8. 종료와 데이터 관리

vLLM과 게이트웨이는 각각 실행한 터미널에서 `Control-C`로 종료합니다.

MongoDB만 종료합니다.

```bash
./scripts/stop-mongodb.sh
```

컨테이너를 종료해도 대화 기록과 검색 인덱스는 Docker 볼륨에 남습니다. 다음 실행 시 그대로 이어집니다.

MongoDB 볼륨까지 삭제하면 모든 사용자와 대화 기록이 영구 삭제됩니다. 정말 초기화할 때만 실행하세요.

```bash
docker compose down --volumes
```

## 9. 스크립트 목록

| 스크립트 | 역할 |
| --- | --- |
| `scripts/setup.sh` | vLLM, vLLM-Metal, 대화 API 의존성 설치 |
| `scripts/download-model.sh` | Qwen3.5 9B와 다국어 E5 임베딩 모델 다운로드 |
| `scripts/start-mongodb.sh` | MongoDB 8 + 로컬 Vector Search 시작 |
| `scripts/stop-mongodb.sh` | MongoDB 종료, 데이터 볼륨 보존 |
| `scripts/start-server.sh` | Qwen 모델과 OpenAI 호환 vLLM API 시작 |
| `scripts/start-gateway.sh` | 대화·임베딩·Vector Search API와 Swagger 시작 |
| `scripts/test-memory-api.py` | 사용자 격리, 교차 대화 검색, 압축 E2E 테스트 |
| `scripts/test-api.sh` | vLLM 단일 채팅 테스트 |
| `scripts/test-concurrency.sh` | vLLM 동시 추론 테스트 |
| `scripts/k8s-local.py` | Docker Desktop Kubernetes 배포·상태·포트 전달·게이트웨이·검색 테스트 |

## 10. 환경 설정

전체 설정은 `.env.example`을 참고합니다. 게이트웨이는 `.env`보다 명령 앞에 지정한 환경 변수를 우선합니다. 모델 서버의 실행 메모리 설정도 명령 앞에 환경 변수로 덮어쓸 수 있습니다.

```bash
GPU_MEMORY_UTILIZATION=0.50 \
MAX_MODEL_LEN=4096 \
MAX_NUM_SEQS=1 \
./scripts/start-server.sh
```

24GB Mac의 기본값은 `0.55 / 8192 / 2`입니다. 메모리 부족이 발생하면 먼저 브라우저, IDE 등 큰 앱을 종료하고 위 값을 낮추세요. 동시 요청 수를 1로 낮추면 두 사용자가 대화할 수 없는 것이 아니라 추론 요청이 대기열에서 하나씩 처리됩니다.

Vector Search 설정은 `.env`에서 조절합니다.

```dotenv
VECTOR_SEARCH_ENABLED=true
VECTOR_SEARCH_LIMIT=5
VECTOR_SEARCH_NUM_CANDIDATES=100
VECTOR_SEARCH_MIN_SCORE=0.72
VECTOR_MEMORY_MAX_CHARS=1000
VECTOR_BACKFILL_ON_START=true
EMBEDDING_MODEL=intfloat/multilingual-e5-small
EMBEDDING_DIMENSIONS=384
```

기존 완료 메시지에 임베딩이 없으면 게이트웨이 시작 시 자동으로 채웁니다. 모델을 바꾸면 기존 메시지도 다시 임베딩합니다. 데이터가 많으면 시작 시간이 길어질 수 있으며 `VECTOR_BACKFILL_ON_START=false`로 자동 처리를 끌 수 있습니다.

임베딩 모델을 바꿀 때는 `EMBEDDING_DIMENSIONS`도 모델 출력 차원과 일치해야 합니다. 차원이나 필터 정의가 기존 인덱스와 다르면 서버가 오류로 중단하며 자동으로 인덱스를 덮어쓰지 않습니다. 새 `VECTOR_SEARCH_INDEX` 이름을 설정하거나 별도 인덱스 마이그레이션을 수행하세요. 임베딩은 CPU에서 실행해 Metal 모델과 GPU 메모리 경합을 줄입니다.

## 11. 문제 해결

### Docker 자격 증명 단계에서 이미지 다운로드가 멈춤

Docker Desktop을 완전히 종료했다가 다시 실행한 뒤 아래 명령으로 공개 이미지를 먼저 받습니다.

```bash
docker pull mongodb/mongodb-atlas-local:8.3.4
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

### Vector Search 인덱스가 `ready`가 아님

MongoDB 컨테이너가 `healthy`인지 확인하고 게이트웨이를 재시작합니다. 검색 인덱스는 최초 한 번 생성되며 준비될 때까지 최대 120초 기다립니다.

```bash
docker compose ps
docker compose logs mongodb
curl http://127.0.0.1:8080/health
```

### Docker에서 `read-only file system` 오류가 발생함

이는 애플리케이션 오류가 아니라 Docker Desktop 내부 VM 디스크 문제입니다. 먼저 Docker Desktop을 완전히 종료한 뒤 다시 시작하세요. 계속 발생하면 중요한 Docker 볼륨을 백업한 후 Docker Desktop의 진단·복구 기능을 사용해야 합니다. 데이터 보존이 필요하면 볼륨을 임의로 삭제하지 마세요.

### MongoDB 계정 변경 후 인증 실패

MongoDB 초기 계정은 볼륨을 처음 만들 때만 적용됩니다. 기존 볼륨을 유지하면서 `.env`의 계정만 바꾸면 일치하지 않습니다. 기존 계정을 사용하거나, 필요한 데이터를 백업한 뒤 볼륨을 초기화하세요.

## API 역할 정리

- 애플리케이션 대화: `http://127.0.0.1:8080/docs`의 `/api/*`
- 모델 자체 테스트: `http://127.0.0.1:8000/docs`의 `/v1/chat/completions`
- 장기 기억 검색: `POST /api/users/{user_id}/memory/search`
- MongoDB와 검색 인덱스는 게이트웨이가 관리합니다.

가상환경, Qwen·임베딩 모델 캐시, 로그는 프로젝트 내부에 저장되고 MongoDB 대화 데이터와 Vector Search 인덱스는 Docker 볼륨에 저장됩니다.
