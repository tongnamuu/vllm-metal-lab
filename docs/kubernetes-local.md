# Docker Desktop Kubernetes: MongoDB와 Search 분리 실습

Docker Desktop이 아닌 개발 클러스터에서 직접 설치하려면 [개념·CRD·수동 설치 안내](kubernetes-dev-guide.md)를 사용하세요. 로컬 전용 스크립트와 구분된 절차입니다.

> 구성 파일과 실행 절차를 준비했습니다. 현재 로컬 Docker Desktop 클러스터 생성 오류로 실제 배포·검색 검증은 아직 완료하지 못했습니다. 아래 Ready 조건을 확인한 뒤 진행하세요.

## 무엇이 따로 실행되나요?

| 구성 요소 | 역할 | 이 실습의 위치 |
| --- | --- | --- |
| `mongod` | 사용자·대화·메시지·벡터 원본을 저장하고 쿼리를 받는 데이터베이스 | `memory-db-0` Pod |
| `mongot` | DB 변경을 동기화해 별도 검색 인덱스를 만들고 검색을 실행 | `memory-db-search-0-0` Pod |
| MongoDB Operator | 두 워크로드의 설정·인증 연결·StatefulSet을 관리하는 컨트롤러 | `vllm-mongodb-operator` Deployment |
| 게이트웨이 | E5 임베딩 생성, 사용자별 필터, 검색 기억을 포함한 모델 요청 | macOS, `18081` |
| vLLM Metal | Qwen 모델 추론 | macOS, `8000` |

앱은 **MongoDB에만 연결**합니다. `$vectorSearch`를 보내면 `mongod`가 `mongot`에 검색을 요청합니다. Search용 HTTP API를 앱에 직접 연결하는 구조가 아닙니다. DB 원본과 Search 인덱스는 별도 PVC(영구 저장 공간)를 사용합니다. 검색 반영은 비동기이므로 저장 직후에는 결과가 늦게 나타날 수 있습니다.

MongoDB Community `8.3.4`, MongoDB Search `1.70.1`, MCK Helm chart `1.12.0`을 고정합니다. Community + Search에는 MongoDB 8.3 이상과 TLS가 필요합니다. [공식 설치 안내](https://www.mongodb.com/docs/kubernetes/current/tutorial/install-fts-vs-with-community/), [Search CR 설정](https://www.mongodb.com/docs/kubernetes/current/reference/fts-vs-settings/)

## 1. 준비

프로젝트 루트에서 실행합니다. 기존 모델·게이트웨이 설치는 루트 README의 `setup.sh`를 먼저 완료하세요.

```bash
brew install kubectl helm
uv pip install --python .venv/bin/python -r requirements-kubernetes.txt
```

Docker Desktop → Kubernetes → Create cluster에서 **kind, 노드 1개**를 권장합니다. 여러 노드를 만들더라도 모두 한 Mac과 Docker VM 자원을 공유하므로 실제 서버 수준의 장애 분리는 아닙니다. [Docker Desktop Kubernetes 안내](https://docs.docker.com/desktop/use-desktop/kubernetes/)

```bash
docker desktop kubernetes status
kubectl --context docker-desktop get nodes
kubectl --context docker-desktop get storageclass
```

노드가 `Ready`이고 기본 StorageClass가 있어야 합니다. `starting`, `failed to start`, `connection refused`, `context not found` 상태에서는 배포하지 마세요. 다른 프로젝트의 kind 클러스터로 컨텍스트를 바꿔 대신 실행하지 않습니다.

24GB Mac에서는 다른 Kubernetes 클러스터·Java 앱·Qwen을 모두 함께 실행하면 메모리가 부족할 수 있습니다. Docker VM 메모리는 Mac 전체 메모리와 별개로 한도가 있습니다. 먼저 DB/Search만 검증하고 나서 모델을 켜는 순서를 권장합니다. 아래 수치는 실습용 설정이지 운영 용량 산정값이 아닙니다.

| 컨테이너 | 메모리 요청 | 메모리 상한 |
| --- | --- | --- |
| Operator | 200Mi | 512Mi |
| mongod | 512Mi | 1536Mi |
| DB 관리 agent | 256Mi | 1Gi |
| mongot | 1Gi | 3Gi |

여기에 Kubernetes 자체와 기타 컨테이너의 메모리가 추가됩니다. 요청량 합계만큼만 쓰도록 제한되는 것은 아닙니다.

## 2. 배포

```bash
.venv/bin/python scripts/k8s-local.py up
```

이 명령은 다음을 수행합니다.

1. `docker-desktop`의 로컬 API 주소와 기본 StorageClass를 확인합니다.
2. `vllm-memory-lab` namespace를 만들고 무작위 비밀번호와 로컬 TLS 인증서를 준비합니다.
3. 공식 MongoDB Operator를 설치합니다. 감시는 이 namespace로 제한하지만 CRD·일부 RBAC·webhook은 클러스터 범위입니다. 기존 MongoDB Operator 흔적이 있으면 자동 인수하지 않고 멈춥니다.
4. 1-member Replica Set `mongod`와 1-replica `mongot`를 차례로 배포합니다.
5. 두 Custom Resource의 `Running` 상태를 기다립니다. 최초 이미지 다운로드에는 시간이 걸립니다.

YAML 위치:

- `k8s/local/operator-values.yaml`: Operator 감시 범위와 자원 설정
- `k8s/local/mongodb.yaml`: MongoDB, 계정·권한, DB/로그 PVC
- `k8s/local/search.yaml`: Search, DB 동기화 계정 참조, 별도 인덱스 PVC

기존 Compose의 `27017` 데이터나 `.env`는 수정하지 않습니다. Kubernetes는 **빈 새 DB**로 시작합니다. 기존 대화가 필요하면 추후 `mongodump`/`mongorestore`로 옮기고 검색 인덱스를 생성해야 합니다. Compose 볼륨을 Kubernetes PVC로 직접 연결하지 마세요.

## 3. 연결과 Swagger

터미널 1: DB를 **localhost에만** 전달합니다. 터미널을 계속 열어 둡니다.

```bash
.venv/bin/python scripts/k8s-local.py forward
```

이는 `127.0.0.1:27018 → Kubernetes MongoDB:27017`입니다. Search는 외부로 노출하지 않습니다. DB Pod가 재생성되면 port-forward를 다시 실행해야 할 수 있습니다.

터미널 2: Qwen이 아직 꺼져 있다면 실행합니다. 이미 `8000`에서 실행 중이면 중복 실행하지 않습니다.

```bash
./scripts/start-server.sh
```

터미널 3: Kubernetes용 대화 API를 실행합니다.

```bash
.venv/bin/python scripts/k8s-local.py gateway
```

- Swagger: <http://127.0.0.1:18081/docs>
- 상태: <http://127.0.0.1:18081/health>
- 기존 Compose용 API `18080`과 분리됩니다.

앱 계정은 `vllm_memory` DB의 `readWrite`/`dbAdmin`만 사용하며 관리용 root 계정으로 게이트웨이를 띄우지 않습니다. URI에는 `tls=true`, 로컬 CA 파일, 1노드 port-forward용 `directConnection=true`가 설정됩니다. TLS 인증서 검증을 끄지 않습니다.

포트를 변경하려면 양쪽에 같은 DB 포트를 지정하세요.

```bash
.venv/bin/python scripts/k8s-local.py forward --port 27019
.venv/bin/python scripts/k8s-local.py gateway --port 27019 --gateway-port 18082
```

## 4. 실제 검색 테스트

DB + Search가 준비되고 port-forward가 실행 중이어야 합니다. 첫 테스트는 Qwen이나 게이트웨이 없이 로컬 E5 임베딩과 실제 MongoDB Vector Search를 사용합니다.

```bash
.venv/bin/python scripts/k8s-local.py test
```

관리 계정으로 고유한 임시 테스트 DB를 생성하고 테스트 후 **그 DB만 삭제**합니다. 사용자별 필터, 임베딩 자동 보충, 최근 메시지 제외, 압축 원문 검색을 검증합니다.

Qwen까지 포함한 전체 E2E는 먼저 위 게이트웨이를 `Control-C`로 종료한 뒤 빠른 압축 설정으로 실행합니다.

```bash
COMPACTION_TRIGGER_MESSAGES=4 \
COMPACTION_BATCH_MESSAGES=2 \
COMPACTION_KEEP_RECENT_MESSAGES=2 \
.venv/bin/python scripts/k8s-local.py gateway
```

다른 터미널:

```bash
GATEWAY_BASE_URL=http://127.0.0.1:18081 .venv/bin/python scripts/test-memory-api.py
```

이 테스트는 실습 DB에 사용자·대화 데이터를 남깁니다. `/health`에서 `vector_search.status=ready`도 확인하세요. Pod의 `Running`만으로 검색 기능이 검증되는 것은 아닙니다.

## 5. 상태와 로그

```bash
.venv/bin/python scripts/k8s-local.py status
kubectl --context docker-desktop -n vllm-memory-lab get events --sort-by=.lastTimestamp
kubectl --context docker-desktop -n vllm-memory-lab logs deployment/vllm-mongodb-operator --tail=100
kubectl --context docker-desktop -n vllm-memory-lab logs memory-db-0 -c mongod --tail=100
kubectl --context docker-desktop -n vllm-memory-lab logs memory-db-search-0-0 --tail=100
```

- `Pending`: PVC 바인딩과 노드 자원 부족 이벤트부터 확인합니다.
- `ImagePullBackOff`: 레지스트리 연결·이미지 접근을 확인합니다.
- `OOMKilled`: 메모리 상한 또는 Docker VM 전체 메모리가 부족한지 확인합니다. 다른 프로젝트를 무단 종료하지 마세요.
- `TLS/authentication failed`: 기존 로컬 인증서/비밀번호와 Secret을 확인합니다. 검증 비활성화나 비밀번호 재생성으로 우회하지 마세요.
- Operator가 관리하는 StatefulSet을 직접 수정하면 원복될 수 있습니다. 해당 Custom Resource YAML을 수정하고 `up`을 재실행하세요.

## 6. 인증서와 데이터 보존

로컬 CA 개인키, 서버 인증서, 비밀번호는 git-ignored `.cache/kubernetes/credentials/`에 생성합니다. 파일 권한은 `600`, 디렉터리는 `700`입니다. Secret은 stdin으로 전달하며 명령 인수에 비밀번호를 넣지 않습니다. Kubernetes Secret의 base64 인코딩 자체는 암호화가 아니므로 클러스터 관리자 접근도 보호해야 합니다.

재실행 시 기존 파일을 재사용합니다. 인증서는 발급 후 **365일** 유효하며 자동 갱신하지 않습니다. 만료 7일 전부터 배포 스크립트가 중단합니다. 이것은 로컬 실습용 발급 방식이며 운영에는 자동 갱신 가능한 PKI/cert-manager 등을 사용해야 합니다.

**DB를 사용하는 동안 이 credentials 디렉터리를 캐시 청소 대상으로 삭제하지 마세요.** 안전한 별도 위치에 백업해야 합니다. PVC/Secret이 있는데 로컬 인증 정보가 없으면 스크립트는 새 비밀번호로 덮어쓰지 않고 중단합니다.

port-forward·게이트웨이·모델 터미널은 `Control-C`로 종료할 수 있지만 **이것만으로 Kubernetes Pod가 내려가지는 않습니다.** Docker Desktop에서 Kubernetes를 멈추면 클러스터의 다른 워크로드에도 영향을 줍니다. 이 스크립트에는 자동 삭제/초기화 명령을 넣지 않았습니다.

DB PVC `2Gi`, 로그 PVC `1Gi`, Search PVC `2Gi`를 별도로 요청하며 기본 StorageClass를 사용합니다. Pod 재시작과 PVC 삭제는 다릅니다. namespace/PVC 삭제나 Docker Desktop Kubernetes Reset은 데이터를 잃을 수 있고 PVC 자체가 백업은 아닙니다. 중요 데이터는 `mongodump` 등으로 별도 백업하세요.

## 운영 환경과 다른 점

이 구성은 장애 대비용이 아닙니다. DB가 1개라 멈추면 읽기/쓰기가 중단되고 Search가 1개라 멈추면 검색이 중단됩니다. Search replica 숫자만 늘려도 바로 고가용성이 완성되는 것은 아니며 Operator의 L7 부하 분산 설정 등 별도 설계가 필요합니다.

운영에는 여러 노드/장애 도메인, DB Replica Set 멤버 구성, Search 복제와 라우팅, 백업·복구 훈련, 인증서 갱신, 접근 제어, 모니터링, 실제 데이터에 맞는 자원·디스크 용량 산정이 추가로 필요합니다. 이번 단계에서는 먼저 두 프로세스의 역할과 연결을 확인합니다.
