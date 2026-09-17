# 개발 Kubernetes에서 MongoDB + Search 직접 설치하기

이 문서는 `mongod`, `mongot`, CRD, Operator를 처음 접하는 개발자를 위한 수동 설치 안내입니다. Docker Desktop이 아닌 **본인의 개발 Kubernetes context**를 지정해서 실행합니다.

- 목표: MongoDB 1개와 Search 1개를 **별도 Pod·별도 PVC**로 배포하고 실제 검색까지 확인하기
- 범위: 개발 실습용, 고가용성/운영 구성 아님
- 버전: MongoDB Community `8.3.4`, Search `1.70.1`, MongoDB Controllers for Kubernetes(MCK) chart `1.12.0`
- 확인 기준일: 2026-09-18
- 검증 상태: MongoDB/Search YAML은 MCK 1.12.0, Issuer/Certificate 예제는 cert-manager v1.21.2의 CRD 스키마로 검사했습니다. Bash/Python 예제의 문법도 확인했습니다. **이 안내 전체를 개발 클러스터에서 실제 실행한 결과는 아직 없습니다.**

DB와 Search만 검증할 때는 Qwen, vLLM, E5 모델이 필요 없습니다. 먼저 1~10절을 완료하고 마지막에 애플리케이션을 연결하세요. 로컬 자동 실행은 별도 [Docker Desktop 안내](kubernetes-local.md)를 참고합니다.

## 1. mongod와 mongot부터 이해하기

| 이름 | 하는 일 | 이 프로젝트에서 저장하는 것 |
| --- | --- | --- |
| `mongod` | MongoDB 서버. 읽기·쓰기와 집계 쿼리를 받음 | 사용자, 대화, 메시지, 임베딩 벡터 원본 |
| `mongot` | MongoDB Search 서버. 원본을 동기화해 검색 인덱스를 만들고 검색 수행 | 전문 검색·벡터 검색용 인덱스 |
| `mongodb-agent` | Operator가 원하는 DB 설정을 적용하고 상태를 관리 | MongoDB Pod 안에서 관리용 컨테이너로 실행 |
| MongoDB Operator | Kubernetes 리소스를 감시하고 DB/Search 구성을 관리 | 자체가 대화 데이터베이스나 검색 엔진은 아님 |

앱은 `mongod`에 연결합니다. 앱이 `$search`(전문 검색) 또는 `$vectorSearch`(벡터 검색)를 요청하면 `mongod`가 `mongot`와 통신합니다. 앱에서 `mongot`에 직접 연결하거나 Search를 외부 HTTP API로 노출하지 않습니다.

MongoDB에 벡터를 저장하는 것과 벡터 검색 인덱스를 만드는 것은 다른 작업입니다. Search Pod가 떠 있어도 컬렉션에 검색 인덱스를 생성하기 전에는 검색할 수 없습니다. 일반 `createIndex()`로 생성하는 DB 인덱스와 Search 인덱스도 다릅니다.

벡터 생성은 또 다른 역할입니다. 이 프로젝트는 게이트웨이의 E5 모델로 384차원 벡터를 만듭니다. 이번 구성은 외부 자동 임베딩 서비스를 사용하지 않으므로 Voyage API 키가 필요 없습니다.

원본 저장과 검색 인덱스 갱신 사이에는 지연이 있습니다. 쓰기 성공 직후 검색 결과가 잠시 비어 있어도 곧바로 데이터 유실을 뜻하지는 않습니다.

## 2. CRD, CR, Operator는 각각 무엇인가요?

Kubernetes는 기본적으로 `Pod`, `Service`, `Deployment` 같은 종류를 압니다. `MongoDBCommunity`, `MongoDBSearch`라는 종류는 기본 제공하지 않습니다.

| 개념 | 뜻 | 비유 |
| --- | --- | --- |
| CRD, CustomResourceDefinition | 새로운 리소스 **종류와 필드 규칙**을 Kubernetes API에 등록 | 신청서 양식 등록 |
| CR, Custom Resource | 등록된 종류로 만든 **실제 설정 객체** | 작성해서 제출한 신청서 |
| Operator | CR을 감시하고 실제 StatefulSet·Pod·Service 등을 구성하는 프로그램 | 신청서를 처리하는 담당자 |

예를 들어 `kind: MongoDBSearch`, `metadata.name: memory-db` YAML은 **CR**입니다. CRD 자체가 아닙니다.

- CRD가 없으면: `no matches for kind "MongoDBSearch"` 오류가 발생합니다.
- CRD만 있으면: 설정 객체는 저장할 수 있어도 담당 Operator가 없으므로 Search Pod가 만들어지지 않습니다.
- Operator만 있고 CR이 없으면: 담당자는 실행 중이지만 배포할 DB/Search를 요청하지 않은 상태입니다.
- 둘 다 준비되면: CR의 `spec`을 보고 Operator가 실제 상태를 맞추며 `status`를 갱신합니다.

CRD는 **클러스터 전체 범위**입니다. 반면 아래의 MongoDBCommunity/MongoDBSearch CR은 namespace 범위입니다. namespace만 새로 만든다고 CRD 설치·변경의 영향까지 격리되는 것은 아닙니다. [Kubernetes Custom Resources 설명](https://kubernetes.io/docs/concepts/extend-kubernetes/api-extension/custom-resources/)

### 이번 구성에서 필요한 MongoDB CRD

| CRD의 정확한 이름 | `apiVersion` / `kind` | 사용 목적 |
| --- | --- | --- |
| `mongodbcommunity.mongodbcommunity.mongodb.com` | `mongodbcommunity.mongodb.com/v1` / `MongoDBCommunity` | Community Replica Set |
| `mongodbsearch.mongodb.com` | `mongodb.com/v1` / `MongoDBSearch` | Search 워크로드 |

MCK **chart 1.12.0 패키지에는 총 8개 CRD**가 포함되어 있습니다. 위 2개 외에 다음 6개도 기본 설치됩니다.

```text
mongodb.mongodb.com
mongodbmulticluster.mongodb.com
mongodbusers.mongodb.com
opsmanagers.mongodb.com
clustermongodbroles.mongodb.com
voyageais.ai.mongodb.com
```

이 안내에서는 나머지 CR을 생성하지 않습니다. 예를 들어 `MongoDB`는 여기서 쓰는 `MongoDBCommunity`와 다른 종류이며, Community 예제에 Enterprise/Ops Manager용 YAML을 섞지 않습니다. 이 Community 구성에는 Ops Manager/Cloud Manager가 필요하지 않습니다. [MongoDB 구성별 호환성](https://www.mongodb.com/docs/search/self-managed/current/deployment/compatibility-requirements/)

**CRD는 직접 작성하지 않습니다.** 서버·Operator 버전에 맞는 공식 chart의 정의를 사용합니다. 핵심 2개만 직접 추출해서 설치하는 변형도 이 안내의 기본 경로가 아닙니다.

### TLS를 위한 cert-manager CRD

이 안내는 cert-manager의 `Issuer`와 `Certificate`를 사용합니다. 따라서 `issuers.cert-manager.io`, `certificates.cert-manager.io`, 발급 과정에서 사용하는 `certificaterequests.cert-manager.io`가 필요합니다. cert-manager chart는 다음 6개를 함께 설치합니다.

```text
certificates.cert-manager.io
certificaterequests.cert-manager.io
issuers.cert-manager.io
clusterissuers.cert-manager.io
orders.acme.cert-manager.io
challenges.acme.cert-manager.io
```

이번 예제는 namespace 안의 `Issuer`만 생성합니다. 클러스터 공용 `ClusterIssuer`나 ACME Order/Challenge를 직접 만들지는 않습니다. 이미 사내 PKI로 TLS Secret을 공급한다면 cert-manager 자체는 대체 가능하지만, 필요한 인증서·CA 신뢰 구성은 여전히 준비해야 합니다.

## 3. 시작 전 확인: 관리자 작업과 개발자 작업

| 작업 | 범위 | 공유 클러스터에서의 주의점 |
| --- | --- | --- |
| MongoDB/cert-manager CRD 설치 | 클러스터 전체 | 플랫폼 관리자 승인·기존 버전 확인 |
| Operator/cert-manager 설치 | Deployment 외에 클러스터 RBAC·webhook 포함 | 중복 설치·감시 범위 충돌 확인 |
| MongoDBCommunity/Search CR, Secret, PVC 생성 | 실습 namespace | namespace 권한·ResourceQuota·스토리지 확인 |
| DB 접속·인덱스 생성 | MongoDB 내부 | Kubernetes 권한과 별개의 DB 계정 권한 |

회사 개발 클러스터에서 namespace 권한만 있다면 관리자에게 다음을 요청하세요.

> MCK 1.12.0과 그에 맞는 MongoDB CRD를 준비하고 `vllm-memory-lab` namespace의 MongoDBCommunity/MongoDBSearch를 감시하도록 구성해 주세요. TLS 발급을 위한 cert-manager 또는 승인된 Issuer/인증서 공급 방법, PVC용 StorageClass도 필요합니다. 기존 Operator가 있으면 별도 설치하지 않고 재사용하려고 합니다.

준비물은 `kubectl`, Helm 3 이상, OpenSSL, Python 3, 클러스터 접속 권한입니다. Linux 워커 노드, 이미지 레지스트리 접근, DNS/CNI, 동적 PVC 프로비저닝도 필요합니다. 설치 전 [MCK 플랫폼 호환성](https://www.mongodb.com/docs/kubernetes/current/tutorial/plan-k8s-op-compatibility/)과 [cert-manager 지원 버전](https://cert-manager.io/docs/releases/)을 클러스터 버전과 대조하세요. 무조건 최신 버전으로 바꾸는 방식은 피합니다.

### 명령 실행 규칙

아래는 **이 저장소 루트에서 Bash로 실행**하는 예시입니다. 새 터미널에서도 동일한 변수를 설정하세요. 예시 namespace와 리소스 이름은 기존 YAML 및 인증서 DNS 이름에 맞춰 고정합니다. context 값만 자신의 개발 클러스터 이름으로 변경하세요.

```bash
bash
set -euo pipefail
export K8S_CTX="여기에-개발-context-이름"
export MDB_NS="vllm-memory-lab"
export MCK_VERSION="1.12.0"
export DEV_WORK="$PWD/.cache/kubernetes-dev"
umask 077
mkdir -p "$DEV_WORK"
chmod 700 "$DEV_WORK"

kubectl config get-contexts
kubectl --context "$K8S_CTX" cluster-info
kubectl --context "$K8S_CTX" get nodes -o wide
kubectl --context "$K8S_CTX" get storageclass
kubectl --context "$K8S_CTX" get crd
helm --kube-context "$K8S_CTX" list -A
```

모든 변경 명령에 `--context` 또는 `--kube-context`를 지정합니다. `kubectl config use-context`로 전역 기본값을 바꿀 필요가 없습니다.

`NotReady`, CNI 오류, API 응답 시간 초과가 있으면 먼저 클러스터를 정상화하세요. MongoDB 설치로 해결되는 문제가 아닙니다. 이미 MongoDB Operator/CRD 또는 cert-manager가 보이면 **아래 신규 설치 명령을 바로 실행하지 말고 소유 관리자와 재사용 방식을 확인**합니다.

권한을 점검하는 예시입니다. 전부 가능한지 확인하는 완전한 권한 목록은 아닙니다.

```bash
kubectl --context "$K8S_CTX" auth can-i create customresourcedefinitions.apiextensions.k8s.io
kubectl --context "$K8S_CTX" auth can-i create clusterroles.rbac.authorization.k8s.io
kubectl --context "$K8S_CTX" auth can-i create validatingwebhookconfigurations.admissionregistration.k8s.io
kubectl --context "$K8S_CTX" auth can-i create secrets -n "$MDB_NS"
```

네트워크 정책이나 서비스 메시가 적용되어 있다면 DB↔Search, DNS, Operator↔Kubernetes API, API 서버→webhook 통신이 허용되어야 합니다. 생성된 Service/Pod의 실제 포트를 확인해 정책을 정하세요. 문제 해결을 위해 namespace 전체 보안 정책을 끄지는 않습니다.

## 4. namespace, CRD, MongoDB Operator 설치

**신규 설치가 승인된 경우만** 진행합니다. 이미 설치된 Operator를 재사용한다면 관리자가 CRD 버전, 감시 namespace, 두 종류의 컨트롤러 활성화를 확인한 뒤 5절로 이동하세요.

```bash
kubectl --context "$K8S_CTX" create namespace "$MDB_NS" \
  --dry-run=client -o yaml |
  kubectl --context "$K8S_CTX" apply -f -

helm pull mongodb-kubernetes \
  --repo https://mongodb.github.io/helm-charts \
  --version "$MCK_VERSION" --destination "$DEV_WORK"

# 설치 전에 chart에 포함된 CRD 정의를 눈으로 확인할 수 있습니다.
helm show crds "$DEV_WORK/mongodb-kubernetes-${MCK_VERSION}.tgz" \
  > "$DEV_WORK/mongodb-crds.yaml"

helm upgrade --install vllm-mongodb-operator \
  "$DEV_WORK/mongodb-kubernetes-${MCK_VERSION}.tgz" \
  --kube-context "$K8S_CTX" --namespace "$MDB_NS" \
  -f k8s/local/operator-values.yaml \
  --wait --timeout 10m

kubectl --context "$K8S_CTX" wait --for=condition=Established \
  crd/mongodbcommunity.mongodbcommunity.mongodb.com \
  crd/mongodbsearch.mongodb.com --timeout=120s

kubectl --context "$K8S_CTX" -n "$MDB_NS" rollout status \
  deployment/vllm-mongodb-operator --timeout=300s

kubectl --context "$K8S_CTX" explain mongodbcommunity.spec
kubectl --context "$K8S_CTX" explain mongodbsearch.spec
```

처음 Helm 설치할 때 chart의 `crds/` 정의도 설치됩니다. 따라서 기본 경로에서는 위에서 저장한 `mongodb-crds.yaml`을 따로 `apply`하지 않습니다. 이 파일은 검토용입니다.

이미 CRD가 있으면 Helm이 기존 정의를 건너뛸 수 있습니다. **`helm upgrade`만으로 `crds/`의 정의까지 자동 갱신된다고 생각하면 안 됩니다.** 업그레이드는 관리자가 기존 CR과 호환성을 확인해 별도로 수행해야 합니다. `unknown field`가 난다고 CRD를 삭제 후 재설치하지 마세요. CRD 삭제는 해당 종류의 CR 전체에 영향을 줍니다. [Helm CRD 수명주기 안내](https://helm.sh/docs/chart_best_practices/custom_resource_definitions/)

사용한 [operator-values.yaml](../k8s/local/operator-values.yaml)은 `vllm-memory-lab`만 감시하며 `mongodbcommunity`, `mongodbsearch` 컨트롤러를 켭니다. 경로에 `local`이 있지만 Helm values 자체가 Docker Desktop 전용인 것은 아닙니다. **전용인 것은 `scripts/k8s-local.py`**이므로 이 개발 클러스터 절차에서는 그 스크립트를 실행하지 않습니다.

## 5. TLS 준비: cert-manager와 namespace 전용 CA

이번 Server/Search 조합은 TLS를 사용합니다. DB 비밀번호는 “누구인지” 확인하고 TLS는 통신 암호화와 서버 신뢰를 담당하므로 서로 대체하지 않습니다. [MongoDB Community Search 설치 요건](https://www.mongodb.com/docs/kubernetes/current/tutorial/install-fts-vs-with-community/)

### 5-1. cert-manager가 없다면 관리자 승인 후 한 번만 설치

이미 설치되어 있으면 **재설치하거나 임의 업그레이드하지 않습니다.** 아래 `v1.21.2`는 확인일의 공식 Helm 설치 문서 예시 버전이며, 회사에서 승인한 지원 버전이 있다면 그 버전을 사용하세요.

```bash
helm install cert-manager oci://quay.io/jetstack/charts/cert-manager \
  --version v1.21.2 \
  --kube-context "$K8S_CTX" \
  --namespace cert-manager --create-namespace \
  --set crds.enabled=true --wait --timeout 5m

for component in cert-manager cert-manager-cainjector cert-manager-webhook; do
  kubectl --context "$K8S_CTX" -n cert-manager rollout status \
    "deployment/$component" --timeout=300s
done
```

기존 설치의 namespace/Deployment 이름은 다를 수 있습니다. cert-manager는 클러스터에 한 번 설치하는 공용 구성 요소입니다. [cert-manager 공식 Helm 설치](https://cert-manager.io/docs/installation/helm/)

### 5-2. 실습 namespace에 CA 생성

이 CA는 개발 실습 전용입니다. 회사에서 제공한 Issuer/PKI를 쓰는 경우 아래 자체 CA 생성 대신 승인된 발급 절차를 따르세요. 예시는 `ClusterIssuer`가 아닌 namespace 범위 `Issuer`를 사용합니다.

```bash
kubectl --context "$K8S_CTX" -n "$MDB_NS" apply -f - <<'YAML'
apiVersion: cert-manager.io/v1
kind: Issuer
metadata:
  name: memory-selfsigned
spec:
  selfSigned: {}
---
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: memory-root-ca
spec:
  isCA: true
  commonName: memory-dev-root-ca
  secretName: memory-root-ca
  duration: 8760h
  renewBefore: 720h
  privateKey:
    algorithm: RSA
    size: 2048
    rotationPolicy: Never
  issuerRef:
    name: memory-selfsigned
    kind: Issuer
YAML

kubectl --context "$K8S_CTX" -n "$MDB_NS" wait \
  --for=condition=Ready certificate/memory-root-ca --timeout=300s

kubectl --context "$K8S_CTX" -n "$MDB_NS" apply -f - <<'YAML'
apiVersion: cert-manager.io/v1
kind: Issuer
metadata:
  name: memory-ca
spec:
  ca:
    secretName: memory-root-ca
YAML

kubectl --context "$K8S_CTX" -n "$MDB_NS" wait \
  --for=condition=Ready issuer/memory-ca --timeout=120s
```

### 5-3. DB와 Search 각각의 인증서 발급

DNS 이름은 리소스 이름과 namespace에 맞아야 합니다. 아래는 클러스터 DNS 도메인이 `cluster.local`인 예시입니다. 다른 도메인을 쓰면 SAN도 맞게 바꿉니다. localhost/IP SAN은 뒤의 안전한 port-forward 테스트를 위한 것입니다.

```bash
kubectl --context "$K8S_CTX" -n "$MDB_NS" apply -f - <<'YAML'
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: memory-db-tls
spec:
  secretName: memory-db-tls
  issuerRef: {name: memory-ca, kind: Issuer}
  duration: 2160h
  renewBefore: 360h
  privateKey: {algorithm: RSA, size: 2048, rotationPolicy: Always}
  usages: [digital signature, key encipherment, server auth, client auth]
  dnsNames:
    - localhost
    - memory-db-0
    - memory-db-svc
    - memory-db-svc.vllm-memory-lab.svc.cluster.local
    - memory-db-0.memory-db-svc.vllm-memory-lab.svc.cluster.local
    - '*.memory-db-svc.vllm-memory-lab.svc.cluster.local'
  ipAddresses: [127.0.0.1]
---
apiVersion: cert-manager.io/v1
kind: Certificate
metadata:
  name: memory-db-search-tls
spec:
  secretName: memory-db-search-tls
  issuerRef: {name: memory-ca, kind: Issuer}
  duration: 2160h
  renewBefore: 360h
  privateKey: {algorithm: RSA, size: 2048, rotationPolicy: Always}
  usages: [digital signature, key encipherment, server auth, client auth]
  dnsNames:
    - memory-db-search-0-svc.vllm-memory-lab.svc.cluster.local
    - '*.memory-db-search-0-svc.vllm-memory-lab.svc.cluster.local'
YAML

kubectl --context "$K8S_CTX" -n "$MDB_NS" wait \
  --for=condition=Ready certificate/memory-db-tls \
  certificate/memory-db-search-tls --timeout=300s

# 공개 CA 인증서만 저장합니다. CA 개인키는 꺼내지 않습니다.
kubectl --context "$K8S_CTX" -n "$MDB_NS" get secret memory-root-ca \
  -o jsonpath='{.data.tls\.crt}' |
  python3 -c 'import base64,sys; sys.stdout.buffer.write(base64.b64decode(sys.stdin.buffer.read()))' \
  > "$DEV_WORK/ca.crt"

kubectl --context "$K8S_CTX" -n "$MDB_NS" create configmap memory-db-ca \
  --from-file=ca-pem="$DEV_WORK/ca.crt" \
  --from-file=mms-ca.crt="$DEV_WORK/ca.crt" \
  --from-file=ca.crt="$DEV_WORK/ca.crt" \
  --dry-run=client -o yaml |
  kubectl --context "$K8S_CTX" -n "$MDB_NS" apply -f -
```

DB/Search 인증서 Secret에는 `tls.crt`, `tls.key`가 들어갑니다. CA ConfigMap에는 신뢰할 CA의 공개 인증서만 들어갑니다. `tlsAllowInvalidCertificates`/`tlsAllowInvalidHostnames`로 검증을 끄지 않습니다.

서버 인증서 갱신과 **CA 교체·신뢰 배포는 별개**입니다. 위 CA는 1년, 서버 인증서는 90일 설정입니다. cert-manager가 서버 인증서를 갱신하더라도 MongoDB/Search의 반영 상태를 점검해야 하고, 수동 복사한 CA ConfigMap과 클라이언트 CA 파일은 자동 동기화되지 않습니다. CA 교체·백업·만료 감시는 별도 설계해야 합니다. [cert-manager CA Issuer 주의사항](https://cert-manager.io/docs/configuration/ca/)

## 6. DB 계정 비밀번호 Secret 생성

계정은 세 가지로 분리합니다. Kubernetes ServiceAccount와 MongoDB 로그인 계정은 다릅니다.

| DB 사용자 | 사용처 | 역할 |
| --- | --- | --- |
| `lab-admin` | 관리·필요시 통합 테스트 | `admin.root` |
| `vllm` | 애플리케이션·검색 smoke test | `vllm_memory.readWrite`, `vllm_memory.dbAdmin` |
| `search-sync-source` | mongot가 mongod를 동기화 | `admin.searchCoordinator` |

다음은 **새 실습 namespace의 최초 계정 생성** 명령입니다. 기존 Secret이 있으면 `create`가 실패하며 덮어쓰지 않습니다. 기존 환경에서는 임의 재생성하지 말고 보관한 인증 정보와 Secret을 확인하세요. 비밀번호를 명령 인수로 전달하지 않도록 파일을 사용합니다.

```bash
for account in admin app search; do
  if [ ! -s "$DEV_WORK/$account-password" ]; then
    openssl rand -hex 32 | tr -d '\n' > "$DEV_WORK/$account-password"
  fi
done

kubectl --context "$K8S_CTX" -n "$MDB_NS" create secret generic memory-db-admin-password \
  --from-file=password="$DEV_WORK/admin-password"
kubectl --context "$K8S_CTX" -n "$MDB_NS" create secret generic memory-db-app-password \
  --from-file=password="$DEV_WORK/app-password"
kubectl --context "$K8S_CTX" -n "$MDB_NS" create secret generic memory-db-search-sync-source-password \
  --from-file=password="$DEV_WORK/search-password"
```

`.cache/`는 Git에서 제외되어 있지만 이 디렉터리에는 이제 비밀번호가 있으므로 일반 다운로드 캐시처럼 지우지 않습니다. 안전한 비밀 저장소에 보관하세요. Kubernetes Secret의 base64는 암호화가 아니므로 Secret 조회 RBAC도 제한해야 합니다.

## 7. 저장소·자원 설정 후 MongoDB 배포

먼저 기존 YAML을 작업 디렉터리로 복사합니다. 이 복사는 처음 한 번만 하고, 이후에는 수정한 작업 파일을 재사용하세요.

```bash
cp k8s/local/mongodb.yaml "$DEV_WORK/mongodb.yaml"
cp k8s/local/search.yaml "$DEV_WORK/search.yaml"
```

기본값은 DB 1 member, Search 1 replica이며 기본 StorageClass를 사용합니다. 원본 [mongodb.yaml](../k8s/local/mongodb.yaml)과 [search.yaml](../k8s/local/search.yaml)을 읽고 다음을 개발 환경에 맞춰 수정하세요.

| 수정 위치 | 현재 값 | 확인할 것 |
| --- | --- | --- |
| DB `spec.members` | `1` | 실습 시작값, HA 아님 |
| DB `spec.statefulSet.spec.volumeClaimTemplates` | data 2Gi, logs 1Gi | `spec.storageClassName`을 각 claim에 추가 가능 |
| Search `spec.clusters[0].persistence.single` | 2Gi | `storageClass` 지정 가능 |
| DB/agent `resources` | 작은 실습용 값 | namespace ResourceQuota 및 부하 |
| Search `resourceRequirements`, `jvmFlags` | 상한 3Gi, Java heap 1Gi | heap 외 메모리·인덱스 캐시 여유 필요 |

예를 들어 DB의 두 volumeClaimTemplates 각각에서 다음과 같이 지정합니다. `실제-storage-class`는 3절에서 확인한 이름으로 바꿉니다. 두 제품의 필드명이 다른 점에 주의하세요.

```yaml
# MongoDBCommunity: volumeClaimTemplates 안의 각 spec
spec:
  storageClassName: 실제-storage-class
  accessModes: [ReadWriteOnce]
  resources:
    requests:
      storage: 10Gi
```

```yaml
# MongoDBSearch: spec.clusters[0].persistence
persistence:
  single:
    storage: 10Gi
    storageClass: 실제-storage-class
```

10Gi도 예시일 뿐 운영 권장량은 아닙니다. DB 파일과 검색 인덱스는 별도 디스크를 사용합니다. StorageClass/PVC의 일부 필드는 생성 후 변경이 제한되므로 **첫 배포 전에** 결정하세요. `WaitForFirstConsumer` StorageClass는 Pod가 스케줄되기 전 PVC가 Pending인 것이 정상일 수 있습니다.

MongoDB부터 배포합니다.

```bash
kubectl --context "$K8S_CTX" -n "$MDB_NS" apply \
  --dry-run=server -f "$DEV_WORK/mongodb.yaml"
kubectl --context "$K8S_CTX" -n "$MDB_NS" apply -f "$DEV_WORK/mongodb.yaml"
kubectl --context "$K8S_CTX" -n "$MDB_NS" wait \
  --for=jsonpath='{.status.phase}'=Running \
  mongodbcommunity/memory-db --timeout=900s
kubectl --context "$K8S_CTX" -n "$MDB_NS" get pods,pvc
```

기대 상태는 `memory-db-0` Pod의 `2/2 Ready`와 PVC `Bound`입니다. `2/2`는 DB가 2대라는 뜻이 아니라 **mongod + 관리 agent 컨테이너 2개**라는 뜻입니다.

## 8. Search 배포

```bash
kubectl --context "$K8S_CTX" -n "$MDB_NS" apply \
  --dry-run=server -f "$DEV_WORK/search.yaml"
kubectl --context "$K8S_CTX" -n "$MDB_NS" apply -f "$DEV_WORK/search.yaml"
kubectl --context "$K8S_CTX" -n "$MDB_NS" wait \
  --for=jsonpath='{.status.phase}'=Running \
  mongodbsearch/memory-db --timeout=900s

kubectl --context "$K8S_CTX" -n "$MDB_NS" get mongodbcommunity,mongodbsearch
kubectl --context "$K8S_CTX" -n "$MDB_NS" get pods,pvc,svc
```

기대 상태는 `memory-db-search-0-0`의 Ready, 별도 Search PVC의 Bound입니다. Search CR의 핵심 연결은 다음과 같습니다.

- `source.mongodbResourceRef.name: memory-db`: 동기화할 DB CR
- `source.username: search-sync-source`: 동기화용 DB 사용자
- `source.passwordSecretRef`: 그 사용자 비밀번호가 들어 있는 Secret
- `security.tls.certificateKeySecretRef`: Search 서버 TLS 인증서
- `clusters[0].persistence`: 검색 인덱스 저장 공간

이 Operator 관리 구성에서는 `mongot` 설정 파일과 `mongod`의 Search 연결 파라미터를 사람이 별도로 조립하지 않습니다. 생성된 StatefulSet을 직접 수정하면 Operator가 되돌릴 수 있으므로 **수정 대상은 CR**입니다. Search replica를 2 이상으로 바꾸려면 L7 부하 분산 설정 등도 검토해야 하며 숫자만 올리면 끝나는 것이 아닙니다. [Search CR 필드 설명](https://www.mongodb.com/docs/kubernetes/current/reference/fts-vs-settings/)

## 9. PC에서 안전하게 DB 접속

터미널 A에서 context/namespace 변수를 설정한 후 계속 실행해 둡니다.

```bash
kubectl --context "$K8S_CTX" -n "$MDB_NS" port-forward \
  --address=127.0.0.1 service/memory-db-svc 27018:27017
```

터미널 B에서 3절의 동일한 변수(`K8S_CTX`, `MDB_NS`, `DEV_WORK`)를 설정합니다. Python MongoDB 드라이버가 필요하며, 이 프로젝트의 `.venv`가 준비되어 있으면 그대로 사용합니다. Qwen 설치 없이 DB 테스트만 한다면 다음처럼 별도 가상환경을 만들 수 있습니다.

```bash
python3 -m venv "$DEV_WORK/client-venv"
"$DEV_WORK/client-venv/bin/python" -m pip install 'pymongo>=4.13,<5'
export MDB_PYTHON="$DEV_WORK/client-venv/bin/python"
```

별도 가상환경을 만들지 않고 프로젝트의 기존 환경을 쓴다면 위 블록 대신 `export MDB_PYTHON="$PWD/.venv/bin/python"`을 설정합니다.

앱 계정 Secret에서 비밀번호를 읽어 URI를 만듭니다. URI를 `echo`하거나 메신저/로그에 붙여 넣지 마세요. 다음 블록은 MongoDB 접속 정보를 환경 변수에만 저장합니다.

```bash
MONGODB_URI="$("$MDB_PYTHON" - <<'PY'
import base64, json, os, subprocess
from urllib.parse import quote, urlencode

secret = json.loads(subprocess.check_output([
    "kubectl", "--context", os.environ["K8S_CTX"], "-n", os.environ["MDB_NS"],
    "get", "secret", "memory-db-app-password", "-o", "json"
]))
password = base64.b64decode(secret["data"]["password"]).decode()
query = urlencode({"authSource": "admin", "directConnection": "true", "tls": "true",
                   "tlsCAFile": os.path.join(os.environ["DEV_WORK"], "ca.crt")})
print(f"mongodb://vllm:{quote(password, safe='')}@127.0.0.1:27018/?{query}")
PY
)"
export MONGODB_URI
```

`directConnection=true`는 1-member Replica Set을 로컬 port-forward로 접근하는 이 실습을 위한 설정입니다. 실제 클러스터 안의 앱에서는 Service/Pod DNS와 Replica Set 연결 문자열을 사용하고 CA를 읽기 전용으로 마운트하세요. 여러 멤버의 HA 연결에 이 localhost URI를 그대로 쓰지 않습니다.

## 10. 모델 없이 전문 검색 + 벡터 검색 검증

다음 테스트는 `vllm_memory`에 이름이 무작위인 **테스트 컬렉션만** 생성합니다. 3차원 수동 벡터이므로 모델 다운로드가 필요 없습니다. 종료 시 생성한 컬렉션만 삭제하며 기존 `users`, `messages`, `conversations`는 건드리지 않습니다.

```bash
"$MDB_PYTHON" - <<'PY'
import os, time, uuid
from pymongo import MongoClient
from pymongo.operations import SearchIndexModel

client = MongoClient(os.environ["MONGODB_URI"], serverSelectionTimeoutMS=10000)
collection = client.vllm_memory[f"search_smoke_{uuid.uuid4().hex}"]
try:
    client.admin.command("ping")
    collection.insert_many([
        {"_id": "a", "user_id": "user-a", "text": "coffee morning", "embedding": [1.0, 0.0, 0.0]},
        {"_id": "b", "user_id": "user-b", "text": "coffee evening", "embedding": [1.0, 0.0, 0.0]},
    ])
    collection.create_search_indexes([
        SearchIndexModel(name="smoke-text", type="search", definition={
            "mappings": {"dynamic": False, "fields": {"text": {"type": "string"}}}
        }),
        SearchIndexModel(name="smoke-vector", type="vectorSearch", definition={
            "fields": [
                {"type": "vector", "path": "embedding", "numDimensions": 3, "similarity": "cosine"},
                {"type": "filter", "path": "user_id"},
            ]
        }),
    ])
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        indexes = list(collection.list_search_indexes())
        if any(i.get("status") == "FAILED" for i in indexes):
            raise RuntimeError("Search index build failed; inspect Search logs")
        if len(indexes) == 2 and all(i.get("queryable") and i.get("status") == "READY" for i in indexes):
            break
        time.sleep(2)
    else:
        raise TimeoutError("Search indexes did not become queryable")

    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        text_hits = list(collection.aggregate([
            {"$search": {"index": "smoke-text", "text": {"query": "coffee", "path": "text"}}},
            {"$project": {"_id": 1}},
        ]))
        vector_hits = list(collection.aggregate([
            {"$vectorSearch": {"index": "smoke-vector", "path": "embedding",
                               "queryVector": [1.0, 0.0, 0.0], "numCandidates": 10, "limit": 5,
                               "filter": {"user_id": {"$eq": "user-a"}}}},
            {"$project": {"_id": 1}},
        ]))
        if {d["_id"] for d in text_hits} == {"a", "b"} and [d["_id"] for d in vector_hits] == ["a"]:
            print("PASS: MongoDB connection / full-text search / user-filtered vector search")
            break
        time.sleep(2)
    else:
        raise AssertionError("Search results or user filter did not match")
finally:
    try:
        collection.drop()
    finally:
        client.close()
PY
```

`PASS`가 나오면 단순 Pod 기동뿐 아니라 실제 DB→Search 경로와 검색 인덱스가 동작한 것입니다. 이 smoke test의 전문 검색은 전용 임시 컬렉션 전체를 검색합니다. 실제 다중 사용자 전문 검색 API에도 별도의 사용자 필터 설계가 필요하며, 위 전문 검색 쿼리를 그대로 사용자 데이터에 적용하지 않습니다.

## 11. 이 프로젝트의 게이트웨이 연결

프로젝트 `.venv`, E5 모델, Qwen 서버가 준비되어 있을 때 진행합니다. vLLM Metal은 여전히 Mac에서 실행합니다. 위에서 만든 `MONGODB_URI` 환경 변수를 가진 터미널에서 실행하세요.

```bash
export MONGODB_DATABASE=vllm_memory
GATEWAY_PORT=18081 ./scripts/start-gateway.sh
```

Swagger는 <http://127.0.0.1:18081/docs>, 상태는 <http://127.0.0.1:18081/health>입니다. 이 프로젝트의 게이트웨이는 환경 변수를 `.env`보다 우선하므로 `.env`의 기존 Compose 접속 정보를 덮어쓸 필요가 없습니다.

게이트웨이는 `messages`에 `message-memory-vector` 검색 인덱스를 생성합니다. 정의는 벡터 `embedding` 384차원 + `user_id`, `status`, `embedding_model`, `_id` 필터입니다. 10절의 3차원 테스트 인덱스와는 다른 컬렉션·다른 인덱스입니다. 차원만 바꿔 기존 인덱스를 재사용하지 않습니다.

최상위 health가 `degraded`이면 DB/Search뿐 아니라 Qwen 서버 상태도 구분해서 확인하세요. 이 문서는 앱 자체를 Kubernetes로 배포하는 절차는 포함하지 않습니다. 기존 Compose의 대화 데이터도 자동으로 옮겨지지 않습니다.

## 12. 막힐 때 확인하는 순서

```bash
kubectl --context "$K8S_CTX" -n "$MDB_NS" get mongodbcommunity,mongodbsearch,pods,pvc,svc
kubectl --context "$K8S_CTX" -n "$MDB_NS" get events --sort-by=.lastTimestamp
kubectl --context "$K8S_CTX" -n "$MDB_NS" describe mongodbcommunity memory-db
kubectl --context "$K8S_CTX" -n "$MDB_NS" describe mongodbsearch memory-db
kubectl --context "$K8S_CTX" -n "$MDB_NS" logs deployment/vllm-mongodb-operator --tail=100
kubectl --context "$K8S_CTX" -n "$MDB_NS" logs memory-db-0 -c mongodb-agent --tail=100
kubectl --context "$K8S_CTX" -n "$MDB_NS" logs memory-db-0 -c mongod --tail=100
kubectl --context "$K8S_CTX" -n "$MDB_NS" logs memory-db-search-0-0 --tail=100
```

| 증상 | 먼저 볼 것 |
| --- | --- |
| `no matches for kind` | 해당 context에 CRD가 있는지, API group 오타 여부 |
| `unknown field` | CRD 버전과 YAML/Operator 버전 불일치 |
| CR만 생기고 Pod 없음 | Operator 실행·감시 namespace·컨트롤러 활성화·RBAC |
| `failed calling webhook` | Operator/cert-manager webhook 준비 상태와 API 서버 네트워크 |
| Pod `Pending` | 스케줄러 이벤트, ResourceQuota, 노드 자원, PVC/StorageClass |
| `ImagePullBackOff` | 레지스트리 접근·이미지 태그·워크로드 아키텍처 |
| `OOMKilled` | 컨테이너 memory limit, Java heap 외 메모리, 노드 여유 |
| TLS 검증 실패 | SAN, CA ConfigMap/클라이언트 CA, 만료일, 노드 시각 |
| 인증 실패 | DB 사용자 이름·authSource·Secret, 기존 PVC와 비밀번호 일치 여부 |
| Pod Ready인데 검색 실패 | Search CR/로그, 인덱스 `queryable`/`READY`, 비동기 동기화 지연 |
| port-forward 끊김 | Pod 교체 여부 확인 후 port-forward 재실행 |

로그를 공유할 때 비밀번호·접속 URI·Secret YAML은 제거하세요. 인증서 문제를 검증 비활성화로 우회하거나 CRD/볼륨을 삭제해서 해결하려 하지 않습니다.

## 13. 변경·중지·삭제 시 주의사항

- **변경:** 작업 디렉터리의 MongoDBCommunity/MongoDBSearch YAML을 수정해서 해당 CR에 `apply`합니다. Operator가 생성한 StatefulSet을 직접 고치지 않습니다.
- **PC 연결 종료:** port-forward와 게이트웨이 터미널에서 `Control-C`. 이것은 Kubernetes DB/Search를 중지하지 않습니다.
- **DB Pod 재시작:** PVC가 남으면 데이터를 재사용하지만, 이 1-member 구성에는 중단 시간이 있습니다.
- **Search 손실:** DB 원본과 검색 인덱스는 다른 저장소입니다. DB 백업과 검색 인덱스 정의를 보관하고 재구축 시간을 고려합니다.
- **백업:** PVC는 백업이 아닙니다. 원본 데이터, 사용자/권한, 인덱스 정의, 인증서/키·Secret 복구 방법을 함께 준비하세요.
- **삭제:** namespace/PVC 삭제, StorageClass의 `Delete` 회수 정책은 실제 데이터 삭제로 이어질 수 있습니다. CR 삭제·Helm uninstall의 PVC 처리도 실제 생성 리소스와 정책을 확인해야 합니다.
- **공용 구성 요소:** 실습 정리를 이유로 CRD, 기존 MongoDB Operator, cert-manager를 삭제하면 다른 namespace에 영향을 줄 수 있습니다.

이 문서에는 실수 방지를 위해 `delete namespace`, `delete crd`, PVC 일괄 삭제 명령을 넣지 않았습니다. 정리가 필요하면 먼저 백업·소유 범위·보존 정책을 확인하고 실습 리소스만 지정하세요.

## 완료 체크리스트

- [ ] 변경 대상 개발 context와 namespace를 확인했다.
- [ ] 기존 Operator/cert-manager 설치 여부와 플랫폼 관리자 승인 범위를 확인했다.
- [ ] MongoDB CRD 2종이 Established이고 Operator가 이 namespace를 감시한다.
- [ ] TLS Certificate가 Ready이며 검증을 끄지 않고 접속한다.
- [ ] DB와 Search가 서로 다른 Pod/PVC로 실행되고 두 CR이 Running이다.
- [ ] 10절에서 전문 검색과 사용자 필터 벡터 검색의 PASS를 확인했다.
- [ ] 필요한 경우 게이트웨이의 `vector_search.status=ready`까지 확인했다.
- [ ] 비밀번호·CA·DB 데이터의 백업과 정리 범위를 이해했다.

여기까지가 기능 확인을 위한 개발 실습입니다. 운영 전환은 DB 복제·장애 도메인, Search 복제/L7 라우팅, 용량 산정, 백업 복구 훈련, 관측성, TLS 갱신·CA 교체, 네트워크/사용자 접근 제어를 별도로 설계하는 다음 단계입니다.
