<!-- tut-translation source=README.md sha=0884c8e944fe -->
# 누가 얼마나 자주 호출할 수 있나요? Gateway의 API 키와 요청 빈도 제한

<!-- tut:header -->

<!-- tutorial.yaml에서 `./tut sync`로 생성됨 — 직접 수정하지 마세요. -->
> **상태:** 🚧 작성 중 · **검증된 KServe:** v0.20.0 · **환경:** [`kind-kserve/v1`](../../envs/kind-kserve/v1/) · **GPU:** 불필요
>
> 🌐 [English](README.md)

<!-- /tut -->

LLMInferenceService는 URL에 접근할 수 있는 누구에게나 요청 횟수 제한 없이 응답합니다.
여러 팀이나 고객이 모델 하나를 공유한다면, 유효한 **API 키**를 가진 호출자만 접근할 수
있게 하고 키의 **등급**(gold, silver, bronze)별로 분당 요청 한도를 정할 수 있어야 합니다.
이 튜토리얼에서는 KServe가 만든 HTTPRoute에 Envoy Gateway 정책 두 개를 적용해 두 가지를
설정합니다. LLMInferenceService 자체는 그대로 둡니다. Gateway 뒤에서 Pod를 고르는
스케줄러(InferencePool 뒤의 EPP)와 vLLM은 키나 등급을 알 필요가 없습니다.

> **핵심 질문** Gateway에서 키가 있는 호출자만 모델에 접근하도록 하려면 어떻게 해야
> 할까요? 모델을 그대로 두면서 gold 등급에는 분당 100건, bronze 등급에는 분당 10건을
> 허용하려면 어떻게 해야 할까요?

이 튜토리얼에서 다루는 내용입니다.

- 두 검사가 어디서 실행되는지 살펴봅니다. 요청이 스케줄러나 vLLM Pod에 도달하기 전에
  Gateway의 Envoy 프록시에서 검사합니다. 거부된 요청은 모델 자원을 전혀 쓰지 않습니다.
- API 키로 등급을 정하는 방식을 살펴봅니다. Secret에서 키를 조회하고, 키가 저장된 항목의
  이름을 요청 헤더에 넣습니다. 호출자는 이 헤더 값을 직접 정할 수 없습니다. 여기서는
  등급마다 키가 하나이므로 같은 등급에 한도가 하나 있습니다. gold 키를 가진 호출자는
  모두 같은 한도를 공유합니다.
- *전역* 요청 빈도 제한에 정책 외에 무엇이 필요한지 살펴봅니다. 요청 수를 세는 제한
  서비스와 집계값을 저장하는 Redis가 필요합니다. “분당 10건”은 매 분 0초에 시작하는 고정 구간마다 최대 10건을 허용합니다. 요청 시점부터 거슬러 올라간 60초를 집계하는 방식은 아닙니다.
- 한도가 어떤 단위로 적용되는지 살펴봅니다. 기본적으로 HTTPRoute의 규칙마다 별도로
  집계합니다. KServe가 만든 HTTPRoute에는 규칙이 12개 있습니다. `shared: true`를 설정하면 HTTPRoute에 속한 모든 경로가 한도를 공유합니다.
- 호출자가 `x-ratelimit-*` 응답 헤더에서 한도를 확인하는 방법을 살펴봅니다.

<a href="images/traffic-control-overview.svg" target="_blank"><img src="images/traffic-control-overview.svg" width="720" alt="x-api-key 헤더가 있는 요청이 Gateway의 Envoy 프록시에 들어옵니다. 1단계에서는 Secret 3개에서 API 키를 조회합니다. 키를 찾지 못하면 401로 응답하고, 찾으면 x-user-tier 헤더를 gold, silver, bronze 중 해당하는 값으로 설정합니다. 2단계에서 프록시는 요청 빈도 제한 서비스에 한도 초과 여부를 확인합니다. 이 서비스는 Redis에서 요청 수를 집계합니다. 해당 등급이 이번 분의 한도를 다 쓰면 프록시가 429를 반환합니다. 3단계에서는 요청을 기존과 같이 스케줄러와 vLLM Pod로 보냅니다."></a>

그림을 클릭하면 원래 크기로 열립니다. 숫자는 프록시가 요청을 처리하는 순서입니다.
아래 단계에서도 같은 순서로 구성 요소를 추가합니다.

## 0단계. 환경 준비

KServe LLMInferenceService와 Gateway 구성 요소를 갖춘 Kind 클러스터를 준비하고, 아래에서
사용할 네임스페이스를 만듭니다. 자세한 구성은 위의 환경 링크를 참고합니다. 이 단계는
다시 실행해도 됩니다.

<!-- tut:setup -->

```bash run
# Generated from tutorial.yaml by `./tut sync` — do not edit by hand.
export KSERVE_VERSION="${KSERVE_VERSION:-v0.20.0}"
export NS="${NS:-llmisvc-traffic-control}"
export REPO_ROOT="$(git rev-parse --show-toplevel)"
source "$REPO_ROOT/tools/local-config.sh"   # your settings in .tut.env, if any
export TUT_LIB="$REPO_ROOT/lib"
# pinned CLI tools of the environment, for this shell only
export PATH="$REPO_ROOT/.tools/kind/v0.30.0:$REPO_ROOT/.tools/kubectl/v1.34.13:$REPO_ROOT/.tools/helm/v3.16.3:$REPO_ROOT/.tools/cloud-provider-kind/v0.12.0:$PATH"
# what this tutorial needs from the environment (env_options in tutorial.yaml)
TUT_ENV_TYPES=llmisvc TUT_ENV_MODE=standard TUT_ENV_KEDA=false "$REPO_ROOT/envs/kind-kserve/v1/setup.sh"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
cd "$REPO_ROOT/tutorials/llmisvc-traffic-control"
```

<!-- /tut -->

## 1단계. LLMInferenceService 배포

다른 LLMInferenceService 튜토리얼에서 쓰는 서비스로 시작합니다. CPU에서 실행되는 vLLM
Pod 하나가 `facebook/opt-125m`을 제공합니다. UI에서 LLMInferenceService 학습 경로를
따라왔다면 해당 튜토리얼들이 네임스페이스 하나를 공유합니다. 서비스가 이미 실행 중이므로
이 단계는 건너뜁니다.

<!-- tut:use llmisvc-demo-model -->

<!-- Copied from llmisvc-anatomy (tut:define llmisvc-demo-model) by `./tut sync` — do not edit by hand. -->

```bash run
kubectl apply -f manifests/llmisvc-cpu.yaml -n "$NS"
```

<!-- /tut -->

<details>
<summary>manifests/llmisvc-cpu.yaml</summary>

<!-- tut:include manifests/llmisvc-cpu.yaml -->

```yaml
apiVersion: serving.kserve.io/v1alpha2
kind: LLMInferenceService
metadata:
  name: demo-model
spec:
  model:
    uri: "hf://facebook/opt-125m"
    name: facebook/opt-125m
  replicas: 1
  router:
    scheduler: {}
    route: {}
    gateway: {}
  template:
    containers:
      - name: main
        image: docker.io/vllm/vllm-openai-cpu:v0.19.0-x86_64
        securityContext:
          runAsNonRoot: true
          runAsUser: 1000
        env:
          - name: USER
            value: nonroot
          - name: VLLM_LOGGING_LEVEL
            value: DEBUG
          - name: VLLM_CPU_KVCACHE_SPACE
            value: "1"
          - name: VLLM_ADDITIONAL_ARGS
            value: "--block-size 16"
        resources:
          limits:
            cpu: "2"
            memory: 7Gi
          requests:
            cpu: 200m
            memory: 2Gi
        livenessProbe:
          initialDelaySeconds: 180
          periodSeconds: 30
          timeoutSeconds: 30
          failureThreshold: 8
        readinessProbe:
          initialDelaySeconds: 30
          periodSeconds: 10
          timeoutSeconds: 5
          failureThreshold: 3
```

<!-- /tut -->

</details>

서비스가 `Ready` 상태가 될 때까지 기다립니다. 모델을 내려받고 CPU에서 vLLM을 시작하는 데
몇 분이 걸립니다.

```bash verify
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=900s
```

## 2단계. 정책을 적용하기 전의 서비스

먼저 보호할 대상을 확인합니다. `gateway-url.sh`는 공유 Gateway에서 서비스에 접근할
URL을 출력합니다. URL은 워커 노드의 주소, Gateway의 NodePort, `/<namespace>/<name>` 순으로
구성됩니다.

```bash run
GATEWAY_URL=$("$TUT_LIB/llmisvc/v1/gateway-url.sh" "$NS" demo-model)
echo "$GATEWAY_URL"
```

이 튜토리얼의 두 정책은 HTTPRoute에 적용합니다. 컨트롤러가 이 서비스용으로 만든
HTTPRoute를 확인합니다. 처리하는 경로마다 규칙이 하나씩 있습니다.

```bash run
kubectl get httproute demo-model-kserve-route -n "$NS" \
  -o jsonpath='{range .spec.rules[*]}{.matches[0].path.value}{"  ->  "}{.backendRefs[0].kind}{"\n"}{end}'
```

```text
/llmisvc-traffic-control/demo-model/v1/completions  ->  InferencePool
/llmisvc-traffic-control/demo-model/v1/chat/completions  ->  InferencePool
/llmisvc-traffic-control/demo-model/v1/responses  ->  InferencePool
/llmisvc-traffic-control/demo-model/v1/messages  ->  InferencePool
/v1/completions  ->  InferencePool
/publishers/llmisvc-traffic-control/models/facebook/opt-125m/v1/completions  ->  InferencePool
...
/llmisvc-traffic-control/demo-model  ->  Service
/  ->  Service
```

규칙은 총 12개입니다. 추론 요청은 InferencePool로 가고, 스케줄러가 처리할 Pod를
고릅니다. 서비스 접두사 아래의 나머지 요청은 `/v1/models`처럼 vLLM Service로 바로 갑니다.
서비스 접두사를 뺀 경로나 `/publishers/...` 아래에 있는 같은 경로도 이 HTTPRoute에서
처리합니다. HTTPRoute에 적용한 정책은 규칙 12개 모두에 적용됩니다. 이 규칙 수는 6단계에서
다시 확인합니다.

```bash verify
n=$(kubectl get httproute demo-model-kserve-route -n "$NS" -o jsonpath='{range .spec.rules[*]}x{"\n"}{end}' | grep -c x)
echo "rules in the route: $n"
test "$n" = 12
```

HTTPRoute 이름은 서비스 이름에 `-kserve-route`를 붙인 값입니다. KServe 소스의
`pkg/controller/v1alpha2/llmisvc/router.go`에서 확인할 수 있습니다. 아래 정책은 이
이름으로 HTTPRoute를 참조합니다.

다음 단계에서는 같은 요청을 키만 바꿔 반복해서 보냅니다. 이를 위해 함수 두 개를
정의합니다. `code`는 지정한 API 키로 텍스트 완성 요청을 보내고 HTTP 상태 코드만
출력합니다. 키 값이 비어 있으면 키 없이 요청합니다. `headers`는 응답의 상태 줄과 요청
빈도 제한 헤더를 출력합니다.

```bash run
BODY='{"model":"facebook/opt-125m","prompt":"Hello","max_tokens":5}'
code() {
  curl -s -o /dev/null -w '%{http_code}' --max-time 60 "${GATEWAY_URL}/v1/completions" \
    -H 'Content-Type: application/json' ${1:+-H "x-api-key: $1"} "${@:2}" -d "$BODY"
}
headers() {
  curl -s -o /dev/null -D - --max-time 60 "${GATEWAY_URL}/v1/completions" \
    -H 'Content-Type: application/json' ${1:+-H "x-api-key: $1"} "${@:2}" -d "$BODY" \
    | tr -d '\r' | grep -i -E '^HTTP/|^x-ratelimit'
}
```

이제 키 없이 요청을 보냅니다. 서비스가 `Ready`가 된 뒤에도 HTTPRoute가 요청을 처리하기까지
시간이 조금 걸릴 수 있습니다. 확인 명령은 응답 코드가 200이고 요청 빈도 제한 헤더가 없을
때까지 재시도합니다. (4단계 이후에 이 단계로 돌아오면 이미 정책이 적용된 상태라 401로
응답하며, 확인 명령도 401이면 통과합니다.)

```bash verify retry=10 delay=15
out=$(headers "" || true); echo "$out"
if kubectl get securitypolicy llm-api-key-auth -n "$NS" >/dev/null 2>&1; then
  echo "$out" | grep '^HTTP/1.1 401'
else
  test "$out" = "HTTP/1.1 200 OK"
fi
```

```text
HTTP/1.1 200 OK
```

누구나 응답을 받을 수 있습니다. 아직 요청 수를 집계하지 않으므로 `x-ratelimit` 헤더도
없습니다.

## 3단계. Envoy Gateway에 요청 빈도 제한 서비스 설정

요청 빈도 제한은 *로컬* 또는 *전역*으로 적용할 수 있습니다. 로컬 제한에서는 Envoy
프록시마다 요청을 따로 셉니다. 전역 제한에서는 모든 프록시가 같은 제한 서비스에 문의하므로
프록시가 몇 개든 등급마다 한도가 하나입니다. 이 클러스터에는 Gateway의 프록시 Pod가
하나뿐이므로 로컬 제한을 적용해도 집계 결과는 같습니다. 프록시 Pod가 두 개라면 로컬
제한의 “분당 10건”은 최대 20건이 됩니다. 등급별로 약속한 한도를 지키려면 전역 제한을
써야 합니다. Envoy Gateway는 집계값을 저장할 Redis를 지정해야 제한 서비스를 직접
실행합니다.

이 절의 단계는 공통 단계(`envoy-rate-limit-backend`)입니다. 전역 요청 빈도 제한이 필요한 다른 튜토리얼에서도 이 단계들을 그대로 가져다 씁니다. 여기서 적용하는 매니페스트는 다음과 같습니다.

<details>
<summary>manifests/redis.yaml</summary>

<!-- tut:include manifests/redis.yaml -->

```yaml
# Redis for Envoy Gateway's global rate limit: the place where the request
# counters live. One small Pod, no persistence: a restart forgets the counters.
apiVersion: v1
kind: Namespace
metadata:
  name: redis-system
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: redis
  namespace: redis-system
spec:
  replicas: 1
  selector:
    matchLabels:
      app: redis
  template:
    metadata:
      labels:
        app: redis
    spec:
      containers:
        - name: redis
          image: docker.io/library/redis:7.4.1-alpine
          ports:
            - containerPort: 6379
          resources:
            requests:
              cpu: 10m
              memory: 64Mi
            limits:
              cpu: 500m
              memory: 256Mi
---
apiVersion: v1
kind: Service
metadata:
  name: redis
  namespace: redis-system
spec:
  selector:
    app: redis
  ports:
    - port: 6379
      targetPort: 6379
```

<!-- /tut -->

</details>

<!-- tut:define envoy-rate-limit-backend -->

별도 네임스페이스에 소규모 Redis를 설치합니다. Redis는 디스크에 데이터를 저장하지 않으므로 재시작하면 집계값이 0부터 시작합니다.

```bash run
kubectl apply -f manifests/redis.yaml
kubectl rollout status deployment redis -n redis-system --timeout=180s
```


이제 Envoy Gateway에 Redis 주소를 설정합니다. Envoy Gateway 설정은 환경을 준비할 때 설치한
Helm 릴리스 `eg`에 들어 있습니다. 같은 차트 버전으로 `helm upgrade`를 실행하고
`--reuse-values`로 기존 값을 유지하면서 새 값 두 개를 추가합니다. 이 설정은 클러스터
전체에 적용되므로 이 Envoy Gateway가 관리하는 모든 Gateway에서 제한 서비스를 쓸 수
있습니다. 정리 단계에서 설정을 다시 제거합니다.

```bash run
EG_VERSION=$(helm list -n envoy-gateway-system --filter '^eg$' -o json \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)[0]["chart"].rsplit("-", 1)[1])')
echo "Envoy Gateway chart version: $EG_VERSION"
helm upgrade eg oci://docker.io/envoyproxy/gateway-helm --version "$EG_VERSION" \
  -n envoy-gateway-system --reuse-values \
  --set config.envoyGateway.rateLimit.backend.type=Redis \
  --set config.envoyGateway.rateLimit.backend.redis.url="redis.redis-system.svc.cluster.local:6379"
```

Helm은 차트의 설치 안내 `PLEASE BE PATIENT: Envoy Gateway may take a few minutes to install`을 다시 출력합니다.
실제로 다시 설치하는 항목은 없습니다. `Release "eg" has been upgraded` 줄에서 업그레이드
완료를 확인합니다.

업그레이드로 ConfigMap 하나가 바뀝니다. Envoy Gateway는 재시작 없이 파일 변경을 감지한 뒤
`envoy-ratelimit` Deployment를 만듭니다. 실습에서는 30초에서 1분 남짓 걸렸습니다.
대부분은 kubelet이 변경된 ConfigMap을 Pod에 반영하는 데 걸린 시간입니다. 그동안 확인
명령이 `deployments.apps "envoy-ratelimit" not found`를 출력하고 재시도하는 것은 정상입니다.

```bash verify retry=18 delay=10
kubectl rollout status deployment envoy-ratelimit -n envoy-gateway-system --timeout=60s
cfg=$(kubectl get configmap envoy-gateway-config -n envoy-gateway-system \
  -o jsonpath='{.data.envoy-gateway\.yaml}' | grep -A 4 '^rateLimit:'); echo "$cfg"
echo "$cfg" | grep 'type: Redis' >/dev/null
```

```text
deployment "envoy-ratelimit" successfully rolled out
rateLimit:
  backend:
    redis:
      url: redis.redis-system.svc.cluster.local:6379
    type: Redis
```

<!-- /tut -->

아직 요청에 한도가 적용되지 않습니다. 제한 서비스는 정책에 지정된 요청만 집계합니다.
실제로 Redis에 연결되는지는 6단계에서 Redis에 생긴 집계값으로 확인합니다.

## 4단계. API 키로 호출 권한 제한

`apiKeyAuth`를 설정한 SecurityPolicy를 적용하면 프록시는 해당 HTTPRoute의 모든 요청에서
키를 찾습니다. API 키는 Secret에 저장합니다. 각 Secret 항목의 **키**는 *클라이언트 ID*이고,
**값**은 해당 클라이언트가 보내는 API 키입니다.

<details open>
<summary>manifests/api-keys.yaml</summary>

<!-- tut:include manifests/api-keys.yaml -->

```yaml
# One Secret per tier. In each Secret the KEY is the client ID Envoy Gateway
# reports for a caller, and the VALUE is the API key that caller sends.
# These keys are made up for this tutorial; never commit real ones.
apiVersion: v1
kind: Secret
metadata:
  name: api-keys-gold
type: Opaque
stringData:
  gold: "demo-gold-key-12345"
---
apiVersion: v1
kind: Secret
metadata:
  name: api-keys-silver
type: Opaque
stringData:
  silver: "demo-silver-key-67890"
---
apiVersion: v1
kind: Secret
metadata:
  name: api-keys-bronze
type: Opaque
stringData:
  bronze: "demo-bronze-key-11111"
```

<!-- /tut -->

</details>

여기서는 등급 이름을 클라이언트 ID로 씁니다. 등급마다 Secret 하나와 키 하나를 두어
실습 구성을 간단히 합니다. 한도도 등급별로 적용합니다. gold 키를 받은 호출자는 모두 같은
100건을 나눠 씁니다. (고객별로 한도를 적용하려면 고객마다 클라이언트 ID를 하나씩 부여하고
헤더 값별로 집계하는 규칙을 만들어야 합니다. API에서는 `type: Distinct`를 지원합니다.
이 튜토리얼의 범위에는 포함하지 않습니다.)

정책에는 사용할 Secret과 요청에서 키를 찾을 위치(`extractFrom`의 `x-api-key` 헤더)를
지정합니다. 프록시는 조회한 클라이언트 ID를 전달할 요청의 헤더에 넣습니다
(`forwardClientIDHeader: x-user-tier`). 스케줄러와 vLLM은 `x-user-tier` 헤더를 받지만 사용하지 않습니다. `sanitize: true`를 설정하면 요청을 넘기기 전에 API 키
자체를 지우므로 키가 모델 서버까지 전달되지 않습니다(Envoy Gateway API 참조).
`targetRefs`에는 같은 네임스페이스에서 정책을 적용할 HTTPRoute 이름을 지정합니다.

<details open>
<summary>manifests/security-policy.yaml</summary>

<!-- tut:include manifests/security-policy.yaml -->

```yaml
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: SecurityPolicy
metadata:
  name: llm-api-key-auth
spec:
  targetRefs:
    - group: gateway.networking.k8s.io
      kind: HTTPRoute
      name: demo-model-kserve-route
  apiKeyAuth:
    credentialRefs:
      - group: ""
        kind: Secret
        name: api-keys-gold
      - group: ""
        kind: Secret
        name: api-keys-silver
      - group: ""
        kind: Secret
        name: api-keys-bronze
    extractFrom:
      - headers:
          - x-api-key
    forwardClientIDHeader: x-user-tier
    sanitize: true
```

<!-- /tut -->

</details>

```bash run
kubectl apply -n "$NS" -f manifests/api-keys.yaml -f manifests/security-policy.yaml
```

Envoy Gateway는 HTTPRoute가 연결된 Gateway에 대해 정책을 수락했는지 `status`에 표시합니다.

```bash verify retry=6 delay=5
kubectl get securitypolicy llm-api-key-auth -n "$NS" \
  -o jsonpath='{range .status.ancestors[*]}{.ancestorRef.name}{": "}{range .conditions[*]}{.type}={.status}{" "}{end}{"\n"}{end}' \
  | grep 'kserve-ingress-gateway: Accepted=True'
```

이제 요청 세 가지를 확인합니다. 정책이 수락된 뒤 프록시에 반영되기까지 시간이 조금 걸리므로,
세 응답이 모두 예상과 일치할 때까지 재시도합니다.

```bash verify retry=6 delay=5
none=$(code ""); wrong=$(code not-a-key); gold=$(code demo-gold-key-12345)
echo "no key:    $none"
echo "wrong key: $wrong"
echo "gold key:  $gold"
test "$none" = 401
test "$wrong" = 401
test "$gold" = 200
```

```text
no key:    401
wrong key: 401
gold key:  200
```

401을 반환한 곳은 프록시입니다. 응답 본문에서 확인할 수 있습니다. 정책은 HTTPRoute
전체에 적용되므로 `/v1/models`에도 키가 필요합니다.

```bash verify
curl -s "${GATEWAY_URL}/v1/completions" -H 'Content-Type: application/json' -d "$BODY" \
  | grep 'Client authentication failed'
curl -s -o /dev/null -w '/v1/models without a key: %{http_code}\n' "${GATEWAY_URL}/v1/models" \
  | grep ': 401'
```

이 요청들은 vLLM에 도달하지 않았습니다. vLLM은 처리한 요청마다 로그를 한 줄씩 남깁니다.
키 없이 요청을 5건 보내도 로그는 늘지 않습니다.

```bash verify
served() {
  kubectl logs -n "$NS" -l app.kubernetes.io/component=llminferenceservice-workload \
    --since=30m --tail=-1 | grep -c 'POST /v1/completions' || true
}
before=$(served)
for i in 1 2 3 4 5; do code "" >/dev/null; done
after=$(served)
echo "completions served by vLLM before: $before  after five refused requests: $after"
test "$before" = "$after"
```

이 정책은 Gateway를 거쳐 들어오는 요청에만 적용됩니다. 클러스터 내부의 Pod가 vLLM
Service를 직접 호출하면 프록시를 거치지 않아 키가 필요 없습니다. 이 접근 경로는
NetworkPolicy로 차단할 수 있으며, 이 튜토리얼에서는 다루지 않습니다.

## 5단계. 등급별 요청 빈도 제한

`rateLimit`을 설정한 BackendTrafficPolicy에는 등급마다 규칙이 하나씩 있습니다.
`clientSelectors`로 규칙을 적용할 요청을 고릅니다. 여기서는 프록시가 API 키에 해당하는 클라이언트 ID로 설정한 `x-user-tier` 헤더 값을 기준으로 요청을 고릅니다. `limit`에 허용할 요청 수를 지정합니다.

<details open>
<summary>manifests/rate-limit-policy.yaml</summary>

<!-- tut:include manifests/rate-limit-policy.yaml -->

```yaml
# One rule per tier. A rule applies to the requests whose x-user-tier header
# (set by the SecurityPolicy, never by the caller) has that value.
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: BackendTrafficPolicy
metadata:
  name: llm-tier-rate-limit
spec:
  targetRefs:
    - group: gateway.networking.k8s.io
      kind: HTTPRoute
      name: demo-model-kserve-route
  rateLimit:
    type: Global
    global:
      rules:
        - clientSelectors:
            - headers:
                - name: x-user-tier
                  value: gold
          limit:
            requests: 100
            unit: Minute
        - clientSelectors:
            - headers:
                - name: x-user-tier
                  value: silver
          limit:
            requests: 30
            unit: Minute
        - clientSelectors:
            - headers:
                - name: x-user-tier
                  value: bronze
          limit:
            requests: 10
            unit: Minute
```

<!-- /tut -->

</details>

```bash run
kubectl apply -n "$NS" -f manifests/rate-limit-policy.yaml
```

```bash verify retry=6 delay=5
kubectl get backendtrafficpolicy llm-tier-rate-limit -n "$NS" \
  -o jsonpath='{range .status.ancestors[*]}{.ancestorRef.name}{": "}{range .conditions[*]}{.type}={.status}{" "}{end}{"\n"}{end}' \
  | grep 'kserve-ingress-gateway: Accepted=True'
```

정책 적용 순서와 관계없이 프록시는 두 검사를 정해진 순서로 실행합니다. API 키 필터가
요청 빈도 제한 필터보다 먼저 실행되므로, 제한 규칙이 헤더를 조회할 때 이미 값이 들어
있습니다. 이 순서는 Envoy Gateway 소스의 `internal/xds/translator/httpfilters.go`에서
확인할 수 있습니다.

이제 gold 키로 요청하면 응답 헤더가 3개 더 옵니다. 정책이 프록시에 반영되기까지 시간이
조금 걸리므로, 확인 명령은 헤더가 나타날 때까지 재시도합니다.

```bash verify retry=6 delay=5
out=$(headers demo-gold-key-12345); echo "$out"
echo "$out" | grep -i '^x-ratelimit-limit: 100' >/dev/null
echo "$out" | grep -i '^x-ratelimit-remaining:' >/dev/null
echo "$out" | grep -i '^x-ratelimit-reset:' >/dev/null
```

```text
HTTP/1.1 200 OK
x-ratelimit-limit: 100, 100;w=60
x-ratelimit-remaining: 99
x-ratelimit-reset: 31
```

- `x-ratelimit-limit: 100, 100;w=60`에서 쉼표 앞은 이 요청에 적용되는 한도입니다. 쉼표
  뒤는 한도를 정한 정책의 “60초 구간당 100건”이라는 설정입니다. 일치하는 규칙이 하나면
  두 숫자가 같습니다. 헤더 3개의 순서는 달라질 수 있습니다.
- `x-ratelimit-remaining`은 현재 집계 구간에서 추가로 보낼 수 있는 요청 수입니다. 같은 분 안에 이 단계를
  여러 번 실행하면 값이 줄어듭니다.
- `x-ratelimit-reset`은 현재 구간이 끝날 때까지 남은 초입니다. 다음 분의 0초까지 남은
  시간을 셉니다. 집계 구간은 시계의 분 단위로 고정되며, 요청 시점 기준으로 직전 60초를
  세지 않습니다. 55초에 한도를 다 쓴 호출자는 5초 뒤에 다시 요청할 수 있습니다. 7단계에서
  남은 시간이 줄어드는 모습을 확인합니다.

## 6단계. 요청 한도에 도달하기

한도가 분당 10건인 bronze 키로 요청을 15건 보냅니다.

```bash run
for i in $(seq 1 15); do printf '%s ' "$(code demo-bronze-key-11111)"; done; echo
headers demo-bronze-key-11111
```

```text
200 200 200 200 200 200 200 200 200 200 429 429 429 429 429
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10, 10;w=60
x-ratelimit-remaining: 0
x-ratelimit-reset: 26
```

처음 10건은 정상 응답을 받고, 그 뒤에는 프록시가 `429 Too Many Requests`를 반환합니다.
이때도 모델은 요청을 처리하지 않습니다. 요청 15건을 보내는 루프가 실행되는 도중에 다음 분이 시작되면 200 응답이 10건을 넘을 수 있습니다. 두 집계 구간에 각각 한도가 있기 때문입니다. 같은 구간에서
다시 실행하면 이미 한도를 일부 썼으므로 정상 응답이 줄어듭니다. 확인 명령은 분 경계에 맞춰
실행할 필요 없이, 요청이 한 번 거부될 때까지 최대 11건을 보냅니다.

```bash verify
for i in $(seq 1 11); do c=$(code demo-bronze-key-11111); test "$c" = 429 && break; done
echo "refused after at most 11 requests: $c"
test "$c" = 429
```

집계값은 Redis에 있습니다. Redis에는 경로, 정책 규칙, 집계 구간의 조합마다 요청 수를 저장하는 키가 하나씩 있습니다. 이름 끝에는 구간이 시작된 시각이 초 단위로 붙습니다. 분의 시작 시각이므로
60의 배수입니다. 키의 값은 집계한 요청 수입니다.

```bash run
for k in $(kubectl exec -n redis-system deployment/redis -- redis-cli --scan); do
  echo "$(kubectl exec -n redis-system deployment/redis -- redis-cli get "$k")  ...${k: -60}"
done
```

```text
1  ...demo-model-kserve-route/rule/0/match/0/*_rule-0-match-0_rule-0-match-0_1795968420
17  ...demo-model-kserve-route/rule/0/match/0/*_rule-2-match-0_rule-2-match-0_1795968420
```

이름을 오른쪽부터 읽으면 집계 구간, 정책 규칙(`rule-0`은 gold, `rule-2`는 bronze),
요청이 들어온 HTTPRoute 규칙(`rule/0`, `/v1/completions`) 순입니다. 여기서 bronze의
집계값 17은 시도한 요청이 17건이라는 뜻입니다. 그중 허용된 요청은 10건입니다. 거부된
요청도 계속 집계합니다. 위 확인 명령에서 몇 번 재시도했는지에 따라 숫자가 달라집니다.
키는 구간이 끝난 뒤에도 몇 분간 남으므로 이 단계를 다시 실행하면 이전 구간도 표시됩니다.

**경로마다 한도를 둘까요, HTTPRoute 전체에 한도를 하나 둘까요?** 키 이름에 들어 있는
HTTPRoute 규칙을 눈여겨봅니다. Envoy Gateway는 HTTPRoute 규칙마다 따로 집계하고,
KServe가 만든 HTTPRoute에는 규칙이 12개 있습니다(2단계). 그래서 지금은 bronze의 `/v1/completions` 요청이 거부되어도 다른 모든 경로에서는 bronze 한도 10건이 모두 남아 있습니다.

```bash verify
for i in $(seq 1 11); do test "$(code demo-bronze-key-11111)" = 429 && break; done
out=$(curl -s -o /dev/null -D - "${GATEWAY_URL}/v1/models" -H 'x-api-key: demo-bronze-key-11111' \
  | tr -d '\r' | grep -i -E '^HTTP/|^x-ratelimit'); echo "$out"
echo "$out" | grep '^HTTP/1.1 200' >/dev/null
```

```text
HTTP/1.1 200 OK
x-ratelimit-limit: 10, 10;w=60
x-ratelimit-remaining: 9
x-ratelimit-reset: 56
```

“분당 10건”은 실제로 경로 12개 각각에 분당 10건을 허용한다는 뜻입니다. 규칙에
규칙에 `shared: true`를 설정하면 정책이 적용되는 모든 대상의 요청을 해당 규칙의 카운터 하나에 합산합니다. 각
규칙에 이 한 줄을 추가한 정책을 적용합니다.

```bash run
kubectl apply -n "$NS" -f manifests/rate-limit-policy-shared.yaml
```

<details>
<summary>manifests/rate-limit-policy-shared.yaml</summary>

<!-- tut:include manifests/rate-limit-policy-shared.yaml -->

```yaml
# The same policy with shared: true on every rule: one budget per tier for the
# whole route. Without it every rule of the HTTPRoute (every path) counts on
# its own.
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: BackendTrafficPolicy
metadata:
  name: llm-tier-rate-limit
spec:
  targetRefs:
    - group: gateway.networking.k8s.io
      kind: HTTPRoute
      name: demo-model-kserve-route
  rateLimit:
    type: Global
    global:
      rules:
        - shared: true
          clientSelectors:
            - headers:
                - name: x-user-tier
                  value: gold
          limit:
            requests: 100
            unit: Minute
        - shared: true
          clientSelectors:
            - headers:
                - name: x-user-tier
                  value: silver
          limit:
            requests: 30
            unit: Minute
        - shared: true
          clientSelectors:
            - headers:
                - name: x-user-tier
                  value: bronze
          limit:
            requests: 10
            unit: Minute
```

<!-- /tut -->

</details>

공유 집계값은 새로 생성되므로 bronze에는 다시 10건이 주어집니다. 확인 명령은
`/v1/completions`에서 이 한도를 다 쓴 뒤 바로 `/v1/models`에 요청합니다. 변경된 정책이
프록시에 반영되기까지 시간이 조금 걸리므로 재시도합니다.

```bash verify retry=6 delay=5
for i in $(seq 1 11); do test "$(code demo-bronze-key-11111)" = 429 && break; done
curl -s -o /dev/null -w 'bronze on /v1/models: %{http_code}\n' "${GATEWAY_URL}/v1/models" \
  -H 'x-api-key: demo-bronze-key-11111' | grep 'bronze on /v1/models: 429'
```

**호출자가 등급을 임의로 바꿀 수 없습니다.** bronze 키를 쓰는 호출자가 `x-user-tier:
gold`를 직접 보내도 bronze로 처리됩니다. 프록시가 헤더를 해당 키의 클라이언트 ID로
덮어쓰기 때문입니다. 응답에도 bronze 한도가 표시됩니다.

```bash verify
headers demo-bronze-key-11111 -H 'x-user-tier: gold' | grep -i '^x-ratelimit-limit: 10,'
```

**등급마다 따로 집계합니다.** bronze 요청이 거부되는 동안에도 gold와 silver 요청은 각자의
집계값에 따라 계속 처리됩니다.

```bash verify
headers demo-gold-key-12345
test "$(code demo-gold-key-12345)" = 200
headers demo-silver-key-67890 | grep -i '^x-ratelimit-limit: 30,'
test "$(code demo-silver-key-67890)" = 200
```

**키에 적용되는 규칙이 없으면 요청이 제한되지 않습니다.** Envoy Gateway가 Secret을 감시하므로 정책을 그대로 두고도 키를 추가할 수 있습니다. 네 번째 등급을 계획했지만 요청 빈도 제한 규칙을 빠뜨렸다고 가정하고, gold Secret에 클라이언트 ID가 `platinum`인 두 번째 항목을 추가합니다.

```bash run
kubectl patch secret api-keys-gold -n "$NS" --type merge -p '{"stringData":{"platinum":"demo-platinum-key-22222"}}'
```

새 키로 보낸 요청이 인증을 통과할 때까지 확인을 반복합니다(직접 실행했을 때는 약 3초가 걸렸습니다). 이어서 새 키에 요청 제한이 적용되지 않는 것을 확인합니다. `x-user-tier:
platinum`과 일치하는 규칙이 없으므로 카운터도 헤더도 없고 429 응답도 반환되지 않습니다.

```bash verify retry=6 delay=5
out=$(headers demo-platinum-key-22222); echo "$out"
test "$out" = "HTTP/1.1 200 OK"
for i in $(seq 1 12); do test "$(code demo-platinum-key-22222)" = 200; done
echo "platinum: 12 more requests, all 200"
```

```text
HTTP/1.1 200 OK
platinum: 12 more requests, all 200
```

모든 등급에는 규칙이 있어야 합니다. 추가한 항목을 다시 삭제합니다. 삭제하고 몇 초가 지나면 해당 키로 보낸 요청에 다시 401 응답이 돌아옵니다.

```bash run
kubectl patch secret api-keys-gold -n "$NS" --type merge -p '{"data":{"platinum":null}}'
```

```bash verify retry=6 delay=5
c=$(code demo-platinum-key-22222)
echo "platinum key after removal: $c"
test "$c" = 401
```

## 7단계. 집계 구간이 끝나면 한도 복구

직접 초기화할 필요는 없습니다. 다음 분이 시작되면 bronze 키로 다시 요청할 수 있습니다.
확인 명령은 이때까지 최대 1분간 기다립니다. 재시도하는 동안 `x-ratelimit-reset`을 보면
현재 집계 구간이 끝날 때까지 남은 시간이 줄어듭니다. 새 구간의 첫 응답에서는 값이 다시 60으로
표시됩니다.

```bash verify retry=8 delay=10
headers demo-bronze-key-11111
test "$(code demo-bronze-key-11111)" = 200
```

```text
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10, 10;w=60
x-ratelimit-remaining: 0
x-ratelimit-reset: 20
retry 3/8 failed, sleeping 10s
HTTP/1.1 429 Too Many Requests
x-ratelimit-limit: 10, 10;w=60
x-ratelimit-remaining: 0
x-ratelimit-reset: 10
retry 4/8 failed, sleeping 10s
HTTP/1.1 200 OK
x-ratelimit-limit: 10, 10;w=60
x-ratelimit-remaining: 9
x-ratelimit-reset: 60
```

## 8단계. Redis가 중단되면

카운터는 Redis에 저장됩니다. Redis가 없으면 어떤 일이 일어나는지 확인합니다. 이 튜토리얼에서 설치한 Redis이므로 직접 중지합니다.

```bash run
kubectl scale deployment redis -n redis-system --replicas=0
kubectl wait --for=delete pod -l app=redis -n redis-system --timeout=60s
```

이어서 6단계에서 요청 한도를 모두 소진했던 bronze 키로 요청을 보냅니다.

```bash verify retry=6 delay=5
for i in $(seq 1 12); do test "$(code demo-bronze-key-11111)" = 200; done
out=$(headers demo-bronze-key-11111); echo "$out"
test "$out" = "HTTP/1.1 200 OK"
c=$(code "")
echo "without a key: $c"
test "$c" = 401
```

```text
HTTP/1.1 200 OK
without a key: 401
```

bronze 등급 요청을 연속으로 12건 보내면 모두 200 응답을 받고 요청 빈도 제한 헤더는 없습니다. 요청 빈도 제한은 *페일 오픈(fail-open)* 방식으로 동작합니다. 요청 빈도 제한 서비스가 집계값에 접근할 수 없으면 프록시는 모든 요청을 거부하는 대신 통과시킵니다. API 키 검사는 Redis에 의존하지 않으므로 키가 없는 호출자의 요청은 계속 거부합니다. 장애 시 요청을 허용해도 되는지는 제한을 두는 목적에 따라 다릅니다. 모델의 과부하를 막기 위한 제한은 Redis가 중단된 동안 작동하지 않습니다.

Redis를 다시 시작합니다. 집계값은 0부터 시작하며, 요청 빈도 제한 서비스가 Redis에 연결되는 즉시 제한이 다시 적용됩니다.

```bash run
kubectl scale deployment redis -n redis-system --replicas=1
kubectl rollout status deployment redis -n redis-system --timeout=180s
```

```bash verify retry=12 delay=5
headers demo-bronze-key-11111 | grep -i '^x-ratelimit-limit: 10,'
```

## 정리

정책과 Secret은 네임스페이스를 삭제하면 함께 삭제됩니다. 여기서는 HTTPRoute가 삭제되는
동안 이를 참조하는 리소스가 없도록 정책과 Secret을 먼저 삭제합니다. 그다음 Envoy Gateway
릴리스에서 요청 빈도 제한 설정을 제거합니다. `--reuse-values --set
...rateLimit=null`을
쓰면 Helm이 기존 값을 유지합니다. 실습에서도 ConfigMap이 바뀌지 않았습니다.
`--reset-then-reuse-values`는 차트 기본값 위에 릴리스의 기존 값을 덮어 적용한 뒤, `null`을 적용해 해당 설정을 제거합니다. 실습 후에는 릴리스 값이 튜토리얼 시작 전과 같았고,
ConfigMap에서 `rateLimit` 항목도 사라졌습니다. 이후 Envoy Gateway가 `envoy-ratelimit`
Deployment를 제거합니다. 실습에서는 약 1분 30초가 걸렸으며, 마지막 줄에서 삭제가 끝날
때까지 기다립니다. 릴리스에 해당 설정이 있을 때만 업그레이드를 실행합니다. 제거할 설정이
없으면 `null` 자체가 저장되어 `rateLimit: null`이라는 줄이 생깁니다.

```bash cleanup
kubectl delete -n "$NS" -f manifests/rate-limit-policy-shared.yaml -f manifests/security-policy.yaml \
  -f manifests/api-keys.yaml --ignore-not-found
kubectl delete llminferenceservice demo-model -n "$NS" --ignore-not-found --wait=true
kubectl delete namespace "$NS" --ignore-not-found
# 요청 빈도 제한 설정이 있을 때만 제거합니다.
# "=null"로 다시 업그레이드하면 설정에 "rateLimit: null" 줄이 남습니다.
if helm get values eg -n envoy-gateway-system -o json \
  | python3 -c 'import json, sys; v = json.load(sys.stdin) or {}; sys.exit(0 if ((v.get("config") or {}).get("envoyGateway") or {}).get("rateLimit") else 1)'; then
  EG_VERSION=$(helm list -n envoy-gateway-system --filter '^eg$' -o json \
    | python3 -c 'import json, sys; print(json.load(sys.stdin)[0]["chart"].rsplit("-", 1)[1])')
  helm upgrade eg oci://docker.io/envoyproxy/gateway-helm --version "$EG_VERSION" \
    -n envoy-gateway-system --reset-then-reuse-values \
    --set config.envoyGateway.rateLimit=null
fi
kubectl delete -f manifests/redis.yaml --ignore-not-found
kubectl wait --for=delete deployment/envoy-ratelimit -n envoy-gateway-system --timeout=300s
```

Kind 클러스터 자체는 이 환경의 튜토리얼들이 공유합니다. 클러스터 사용을 마쳤으면 환경의 `teardown.sh`로 클러스터를 삭제합니다.

## 배운 내용

- 두 검사는 Gateway의 Envoy 프록시에서 정해진 순서대로 실행됩니다. API 키를 먼저 확인하고
  요청 빈도 제한을 검사한 뒤, 통과한 요청을 스케줄러와 vLLM으로 보냅니다. 401이나 429는
  프록시가 반환하므로 모델은 해당 요청을 처리하지 않습니다. 이 보호는 Gateway를 거치는
  요청에만 적용됩니다. LLMInferenceService는 그대로 두고, 컨트롤러가 만든 HTTPRoute를
  두 정책에서 이름으로 참조합니다.
- Secret에서 API 키를 조회해 등급을 정합니다. 항목 이름이 클라이언트 ID이며,
  `forwardClientIDHeader`는 이 값을 `x-user-tier`에 넣습니다. 호출자가 해당 헤더에
  값을 넣어도 프록시가 덮어씁니다. 등급마다 키를 하나씩 두면 같은 키를 가진 호출자가
  모두 등급 한도를 공유합니다. 유효한 키여도 클라이언트 ID에 맞는 규칙이 없으면 요청
  빈도 제한을 받지 않습니다.
- 전역 요청 빈도 제한에는 세 가지가 필요합니다. 등급별 규칙을 담은 정책, Redis를 지정하면
  Envoy Gateway가 시작하는 `envoy-ratelimit` 서비스, 규칙별로 시계의 매 분마다 집계값
  하나를 저장하는 Redis입니다. 한도는 시계의 분 단위로 적용되므로 다음 분의 0초에
  복구됩니다. Redis를 쓸 수 없으면 프록시는 API 키 검사를 통과한 요청을 빈도 제한 없이 전달합니다.
- 규칙에 `shared:
  true`가 없으면 HTTPRoute 규칙마다 한도를 따로 집계합니다. KServe의
  HTTPRoute에는 규칙이 12개 있으므로 이 설정이 없을 때 “분당 10건”은 각 경로에서
  분당 10건을 뜻합니다.
- 호출자는 429를 포함한 모든 응답에서 `x-ratelimit-limit`, `x-ratelimit-remaining`,
  `x-ratelimit-reset` 헤더로 한도 상태를 확인합니다.
