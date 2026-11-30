<!-- tut-translation source=README.md sha=25182e7cf6ef -->
# 요청 수와 토큰 수를 함께 세기 - AIGatewayRoute로 토큰 사용량 제한

<!-- tut:header -->

<!-- tutorial.yaml에서 `./tut sync`로 생성됨 — 직접 수정하지 마세요. -->
> **상태:** 🚧 작성 중 · **검증된 KServe:** v0.20.0 · **환경:** [`kind-kserve/v1`](../../envs/kind-kserve/v1/) · **GPU:** 불필요
>
> 🌐 [English](README.md)

<!-- /tut -->

요청 수를 제한할 때는 모델 호출을 모두 똑같이 1건으로 셉니다.
LLM의 작업량을 재기에는 적절하지 않은 방식입니다. 단어 두 개짜리 프롬프트도,
몇 페이지에 달하는 프롬프트도 요청 1건이지만 후자는 모델이 처리하는 데 훨씬
오래 걸립니다. 그래서 LLM 이용을 유료로 제공하는 서비스는 분당 요청 수와
분당 **토큰 수**를 모두 제한합니다. 토큰 수를 제한하려면 Gateway 쪽에서
응답마다 토큰을 몇 개 사용했는지 알아야 합니다. 일반 HTTPRoute는 이 수치를
알 수 없습니다. Envoy AI Gateway의 **AIGatewayRoute**를 사용하면 Gateway가
각 응답을 LLM 응답으로 해석할 수 있습니다. 이 튜토리얼에서는
LLMInferenceService에 이 route를 연결한 뒤 `gold`, `silver`, `bronze` 등급마다
요청 수와 토큰 수를 제한합니다.

> **핵심 질문**  
> 응답에 사용한 토큰 수는 모델만 알고 있습니다. `bronze` 등급에 분당 요청
> 10건과 토큰 300개 한도를 어떻게 함께 적용할 수 있을까요?

다음 내용을 살펴봅니다.

- LLM에 요청 수 한도만 적용하면 왜 부족한지 알아봅니다. 똑같이 1건으로 세는
  요청이라도 처리 비용은 10배 넘게 차이 날 수 있습니다.
- 누가 토큰을 세는지 알아봅니다. AIGatewayRoute는 Gateway의 Envoy 프록시에
  sidecar를 추가합니다. 이 sidecar는 모든 응답의 `usage` 필드를 읽습니다.
  모델과 스케줄러(EPP)는 그대로 동작합니다.
- LLMInferenceService가 별도로 생성된 route를 어떻게 사용하는지 알아봅니다.
  KServe에 route 생성을 맡기는 대신 그 route를 참조합니다. 그러면 서비스 URL이
  바뀌고 이전 route에 연결된 정책은 새 route로 이전되지 않습니다.
- 토큰 한도에서 사용량을 어떻게 차감하는지 알아봅니다. 응답을 보낸 뒤 sidecar가 기록한
  토큰 수만큼 차감합니다. 한도를 넘기는 요청까지는 응답을 받고 그다음 요청부터
  거부됩니다.
- 두 한도가 어떻게 함께 적용되는지 알아봅니다. 요청이 통과하려면 두 한도에
  모두 여유가 있어야 합니다. 요청이 거부되면 응답에서 어느 한도에 걸렸는지
  확인할 수 있습니다.

<a href="images/token-limit-overview.svg" target="_blank"><img src="images/token-limit-overview.svg" width="720" alt="x-api-key 헤더를 포함한 요청이 Gateway의 Envoy 프록시에 들어옵니다. API 키 검사가 x-user-tier 헤더를 설정합니다. 호출량 제한 검사에서는 해당 등급의 현재 1분 구간에 요청 수와 토큰 수가 모두 남아 있는지 호출량 제한 서비스에 확인합니다. 어느 한도든 소진됐으면 429로 응답합니다. 통과한 요청은 InferencePool과 스케줄러를 거쳐 vLLM Pod에 도착합니다. 응답이 돌아올 때 AIGatewayRoute가 프록시 Pod에 추가한 ai-gateway-extproc sidecar가 응답의 usage.total_tokens를 읽습니다. 프록시가 이 수치를 호출량 제한 서비스에 전달하면 서비스는 Redis에 있는 해당 등급의 토큰 카운터에 더합니다."></a>

그림을 클릭하면 원래 크기로 열립니다. 위쪽은 요청이 모델에 도달하는 경로입니다.
아래쪽은 응답이 돌아올 때 이번에 추가되는 처리 과정입니다.

API 키와 전역 호출량 제한은 [LLMInferenceService 트래픽 제어](../llmisvc-traffic-control/)에서
단계별로 설명한 방식대로 사용합니다. 이 튜토리얼만 따로 실행할 수 있도록 두 가지를
여기서도 간단히 설정합니다.

## 0단계 환경 준비

KServe LLMInferenceService와 Gateway 구성 요소가 설치된 Kind 클러스터를
준비하고 아래에서 사용할 네임스페이스를 만듭니다. 환경 구성은 위의 링크에서
확인할 수 있습니다. 이 단계는 다시 실행해도 됩니다.

<!-- tut:setup -->

```bash run
# Generated from tutorial.yaml by `./tut sync` — do not edit by hand.
export KSERVE_VERSION="${KSERVE_VERSION:-v0.20.0}"
export NS="${NS:-llmisvc-aigateway-route}"
export REPO_ROOT="$(git rev-parse --show-toplevel)"
source "$REPO_ROOT/tools/local-config.sh"   # your settings in .tut.env, if any
export TUT_LIB="$REPO_ROOT/lib"
# pinned CLI tools of the environment, for this shell only
export PATH="$REPO_ROOT/.tools/kind/v0.30.0:$REPO_ROOT/.tools/kubectl/v1.34.13:$REPO_ROOT/.tools/helm/v3.16.3:$REPO_ROOT/.tools/cloud-provider-kind/v0.12.0:$PATH"
# what this tutorial needs from the environment (env_options in tutorial.yaml)
TUT_ENV_TYPES=llmisvc TUT_ENV_MODE=standard TUT_ENV_KEDA=false "$REPO_ROOT/envs/kind-kserve/v1/setup.sh"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
cd "$REPO_ROOT/tutorials/llmisvc-aigateway-route"
```

<!-- /tut -->

## 1단계 LLMInferenceService 배포

다른 LLMInferenceService 튜토리얼에서 쓰는 서비스로 시작합니다. CPU에서 실행하는
vLLM Pod 하나가 `facebook/opt-125m` 모델을 제공합니다. UI의 LLMInferenceService
학습 경로를 따라가면 모든 튜토리얼이 같은 네임스페이스를 사용합니다. 이 경우
서비스가 이미 실행 중이므로 이 단계는 건너뜁니다.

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

서비스가 `Ready` 상태가 될 때까지 기다립니다. 모델을 내려받고 CPU에서 vLLM을
시작하는 데 몇 분 걸립니다.

```bash verify
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=900s
```

매니페스트에서 `router` 부분을 살펴봅니다. `route: {}`는 KServe가 이 서비스의
HTTPRoute를 만들도록 지정합니다. `gateway: {}`는 KServe가 기본으로 사용하는
Gateway에 이 HTTPRoute를 연결하도록 지정합니다. 5단계에서는 이 두 줄을 변경합니다.

## 2단계 요청마다 다른 처리 비용

`gateway-url.sh`는 공유 Gateway에서 서비스에 접속하는 URL을 출력합니다. URL에는
작업자 노드의 주소, Gateway의 NodePort, `/<namespace>/<name>`이 차례로 들어갑니다.
4단계부터는 경로 앞의 주소도 필요하므로 따로 저장합니다.

```bash run
GATEWAY_URL=$("$TUT_LIB/llmisvc/v1/gateway-url.sh" "$NS" demo-model)
GATEWAY_ROOT=${GATEWAY_URL%/"$NS"/demo-model}
LLM_URL=$GATEWAY_URL
echo "service: $GATEWAY_URL"
echo "gateway: $GATEWAY_ROOT"
```

아래 단계에서는 같은 프롬프트 두 개를 반복해서 보내므로 두 프롬프트를 한 번만
정의하고 요청을 보낼 함수도 마련합니다. `ask <api-key> <prompt>`는 `$LLM_URL`에 텍스트 생성
요청을 보냅니다. HTTP 상태와 응답의 `usage.total_tokens`에 기록된 토큰 수를 한 줄로
출력합니다. `x-ratelimit-limit`과 `x-ratelimit-remaining` 헤더가 있으면 같은 줄에
출력합니다. `max_tokens`가 1이므로 모델이 토큰을 하나 생성합니다. 따라서 요청
한 건에 드는 비용은 프롬프트의 토큰 수에 1을 더한 값입니다.

```bash run
SHORT='Hi'
LONG=$(printf 'The quick brown fox jumps over the lazy dog. %.0s' 1 2 3 4 5); LONG=${LONG% }
ask() {
  local out
  out=$(curl -s -i --max-time 60 "${LLM_URL}/v1/completions" \
    -H 'Content-Type: application/json' ${1:+-H "x-api-key: $1"} \
    -d "{\"model\":\"facebook/opt-125m\",\"prompt\":\"$2\",\"max_tokens\":1}" | tr -d '\r')
  printf '%s  tokens=%s  %s\n' "$(echo "$out" | head -n 1)" \
    "$(echo "$out" | sed -n 's/.*"total_tokens":\([0-9]*\).*/\1/p')" \
    "$(echo "$out" | grep -i -E '^x-ratelimit-(limit|remaining)' | tr '\n' ' ' || true)"
}
```

각 프롬프트를 한 번씩 보냅니다. 두 요청에 `gold` 등급의 API 키를 넣습니다. 지금은
키를 검사하는 정책이 없어 키를 넣어도 동작은 같습니다. (학습 경로를 따라왔다면
이전 튜토리얼의 API 키 검사가 네임스페이스에 남아 있습니다. 그 경우 이 키로 두
요청이 통과하고, 요청 수 제한 정책이 두 출력 줄에 `x-ratelimit` 헤더를 추가합니다.)
서비스가 `Ready` 상태가 된 뒤 route가 동작하기까지 잠시 걸릴 수 있어 확인을
재시도합니다. (5단계를 마친 뒤 1단계를 다시 실행할 때도 마찬가지입니다.
서비스가 자체 route를 다시 사용하며, route가 교체되는 동안 몇 초간 여기서 500 응답이
나오는 것을 확인했습니다.)

```bash verify retry=10 delay=15
s=$(ask demo-gold-key-12345 "$SHORT"); echo "short: $s"
l=$(ask demo-gold-key-12345 "$LONG");  echo "long:  $l"
echo "$s" | grep '^HTTP/1.1 200 OK  tokens=3 ' >/dev/null
echo "$l" | grep '^HTTP/1.1 200 OK  tokens=52 ' >/dev/null
```

```text
short: HTTP/1.1 200 OK  tokens=3
long:  HTTP/1.1 200 OK  tokens=52
```

둘 다 요청 1건으로 집계됩니다. 짧은 요청에는 토큰 3개가 들었습니다. 모델의
토크나이저가 `Hi` 앞에 텍스트 시작 토큰을 붙이므로 프롬프트에 2개, 응답에 1개를
사용했습니다. 긴 요청에는 시작 토큰 1개, 문장 5개에 각각 10개, 응답에 1개로
총 52개가 들었습니다. 약 17배 차이입니다. 분당 요청 10건으로 제한해도 호출자가
토큰 30개를 쓸 수도 있고 520개를 쓸 수도 있습니다. 프롬프트와 응답이 더 길면
그보다 훨씬 많이 쓸 수 있습니다. 실제 사용량은 응답 본문의 `usage.total_tokens`에
있지만 지금까지 Gateway에서는 이 값을 읽는 구성 요소가 없었습니다.

## 3단계 API 키와 호출량 제한 서비스

새 기능을 설정하기 전에 [LLMInferenceService 트래픽 제어](../llmisvc-traffic-control/)에서
다룬 두 가지 구성이 필요합니다.

- **API 키로 등급을 구분합니다.** Secret 세 개에 API 키를 하나씩 저장합니다.
  각 항목의 이름(`gold`, `silver`, `bronze`)은 Envoy Gateway가 해당 키를 보낸
  호출자의 *클라이언트 ID*로 보고하는 값입니다.
- **전역 호출량 제한에는 사용량을 세는 서비스가 필요합니다.** 카운터를 저장할
  Redis를 지정하면 Envoy Gateway가 호출량 제한 서비스(`envoy-ratelimit`)를
  시작합니다. 분당 N개 한도는 매분 0초에 시작하는 1분 구간마다 별도의 카운터로 집계합니다.

<details>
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

```bash run
kubectl apply -n "$NS" -f manifests/api-keys.yaml
```

Redis와 Envoy Gateway를 설정할 때는 해당 튜토리얼의 공통 단계
`envoy-rate-limit-backend`를 그대로 가져와 사용합니다. 이 단계에서 적용하는
매니페스트는 다음과 같습니다.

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

<!-- tut:use envoy-rate-limit-backend -->

<!-- Copied from llmisvc-traffic-control (tut:define envoy-rate-limit-backend) by `./tut sync` — do not edit by hand. -->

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

아직 API 키 검사나 사용량 집계는 하지 않습니다. 두 기능을 담당하는 정책은
6단계와 7단계에서 적용합니다. 정책을 연결할 route는 아직 만들지 않았습니다.

## 4단계 AIGatewayRoute 생성

환경을 준비할 때 Envoy Gateway와 함께 Envoy AI Gateway도 설치했습니다. 이
컨트롤러는 Envoy Gateway가 관리하는 Gateway에 LLM 기능을 추가합니다.
AIGatewayRoute는 HTTPRoute와 비슷한 route 리소스입니다. 이 route를 지나가는
요청과 응답을 프록시가 LLM 호출로 처리한다는 점이 다릅니다.

<details open>
<summary>manifests/aigateway-route.yaml</summary>

<!-- tut:include manifests/aigateway-route.yaml -->

```yaml
# A route of the Envoy AI Gateway. Its controller turns it into an HTTPRoute
# of the same name and adds a sidecar to the Gateway's proxy that reads every
# request and response of the route as an LLM call.
apiVersion: aigateway.envoyproxy.io/v1beta1
kind: AIGatewayRoute
metadata:
  name: demo-model-ai-route
spec:
  parentRefs:
    - group: gateway.networking.k8s.io
      kind: Gateway
      name: kserve-ingress-gateway
      namespace: kserve
  rules:
    # No matches: every request of the Gateway that no other route takes.
    # The backend is the InferencePool KServe created for the service, so
    # the scheduler (EPP) still picks the Pod.
    - backendRefs:
        - group: inference.networking.k8s.io
          kind: InferencePool
          name: demo-model-inference-pool
  # What the sidecar writes down for each answered request, under these
  # names. A rate limit rule can use any of them as the cost of the request.
  llmRequestCosts:
    - metadataKey: llm_input_token
      type: InputToken
    - metadataKey: llm_output_token
      type: OutputToken
    - metadataKey: llm_total_token
      type: TotalToken
```

<!-- /tut -->

</details>

매니페스트에서 세 가지를 확인합니다.

- `parentRefs`는 KServe가 사용하는 Gateway인 `kserve/kserve-ingress-gateway`를
  가리킵니다. 새 route도 서비스가 현재 사용하는 Gateway에 연결됩니다.
- `backendRefs` 항목은 KServe가 서비스를 위해 만든 InferencePool
  (`<name>-inference-pool`)을 가리킵니다. InferencePool은 서비스의 vLLM Pod와
  엔드포인트를 고르는 스케줄러(EPP)를 한데 묶습니다. route가 InferencePool에
  요청을 보내면 스케줄러가 처리할 Pod를 고릅니다. 따라서 요청이 InferencePool에
  도달하는 경로만 바뀌고 스케줄러는 이전과 같이 동작합니다.
- `llmRequestCosts`는 응답이 반환된 요청마다 기록할 항목의 이름을 지정합니다.
  입력 토큰 수와 출력 토큰 수, 그리고 두 값을 합한 전체 토큰 수를 기록합니다.
  7단계에서 전체 토큰 수를 사용합니다.

먼저 현재 Gateway의 프록시 Pod를 확인합니다.

```bash run
kubectl get pods -n envoy-gateway-system \
  -l gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway \
  -o jsonpath='{range .items[*]}{.metadata.name}{":  "}{.spec.initContainers[*].name}{" "}{.spec.containers[*].name}{"\n"}{end}'
```

```text
envoy-kserve-kserve-ingress-gateway-deaaa49b-6f676c47b8-96zpf:   envoy shutdown-manager
```

컨테이너는 Envoy 본체와 정상 종료를 돕는 보조 컨테이너, 이렇게 두 개입니다.
이제 route를 만듭니다.

```bash run
kubectl apply -n "$NS" -f manifests/aigateway-route.yaml
```

AI Gateway 컨트롤러는 두 가지 작업을 합니다. 먼저 같은 이름의 HTTPRoute를
만듭니다. Envoy Gateway는 이 HTTPRoute를 바탕으로 프록시를 설정합니다. 또 이
Gateway에 추가된 첫 AIGatewayRoute이므로 `ai-gateway-extproc` 컨테이너를 추가해
Gateway의 프록시 Deployment를 재시작합니다(Envoy AI Gateway 소스의
`internal/controller/gateway_mutator.go`). 롤링 방식으로 새 Pod부터 띄우고
기존 Pod를 종료합니다. 여기서 실행했을 때는 약 30초가 걸렸습니다. 공유 Gateway
자체가 바뀌므로 영향은 이 네임스페이스에 한정되지 않습니다. 이제 이 Gateway의
모든 route의 트래픽은 sidecar가 있는 프록시 Pod를 거칩니다. 확인 명령은 route가 수락되고
모든 프록시 Pod에 sidecar가 추가될 때까지 기다립니다. 교체 중에는 sidecar가
아직 없는 기존 Pod와 새 Pod를 모두 출력한 뒤 재시도합니다. 마지막 출력에는
새 Pod만 남습니다.

```bash verify retry=24 delay=5
kubectl get aigatewayroute demo-model-ai-route -n "$NS" \
  -o jsonpath='{.status.conditions[?(@.type=="Accepted")].status}{"\n"}' | grep True
kubectl rollout status deployment -n envoy-gateway-system \
  -l gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway --timeout=120s
pods=$(kubectl get pods -n envoy-gateway-system \
  -l gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway \
  -o jsonpath='{range .items[*]}{.metadata.name}{":  "}{.spec.initContainers[*].name}{" "}{.spec.containers[*].name}{"\n"}{end}')
echo "$pods"
test "$(echo "$pods" | grep -c .)" = "$(echo "$pods" | grep -c ai-gateway-extproc)"
```

```text
True
deployment "envoy-kserve-kserve-ingress-gateway-deaaa49b" successfully rolled out
envoy-kserve-kserve-ingress-gateway-deaaa49b-666bf6b44d-v9wfn:  ai-gateway-extproc envoy shutdown-manager
```

`ai-gateway-extproc`는 *외부 처리기*입니다. Envoy는 AI route의 요청과 응답을
다음 목적지로 보내기 전에 각각 이 처리기에 전달합니다. 그래서 처리기가 응답의
`usage` 필드를 읽을 수 있습니다. 계속 실행되는 초기화 컨테이너 형태의
sidecar이므로 목록 맨 앞에 표시됩니다.

이제 컨트롤러가 만든 HTTPRoute를 확인합니다.

```bash run
kubectl get httproute -n "$NS"
kubectl get httproute demo-model-ai-route -n "$NS" \
  -o jsonpath='{range .spec.rules[*]}{.matches[0].path.type}{" "}{.matches[0].path.value}{"  ->  "}{.backendRefs[0].kind}{" "}{.name}{"\n"}{end}'
```

```text
NAME                      HOSTNAMES   AGE
demo-model-ai-route                   27s
demo-model-kserve-route               4m49s
PathPrefix /  ->  InferencePool
PathPrefix /  ->   route-not-found
```

이제 같은 Gateway에 연결된 두 route로 서비스에 접속할 수 있습니다. KServe가 만든
`demo-model-kserve-route`는 여전히 `/<namespace>/<name>/...`를 처리합니다.
새 route는 `/`와 일치하며, 더 구체적인 route가 처리하지 않는 모든 요청을 받습니다.
첫 번째 규칙은 요청을 InferencePool로 보냅니다. 두 번째는 컨트롤러가 항상
추가하는 폴백 규칙입니다. 앞선 규칙의 일치 조건에 해당하지 않는 요청을
처리합니다. 여기서는 첫 번째 규칙에 일치 조건이 없어 모든 요청을 받으므로 두
번째 규칙까지 도달하는 요청은 없습니다. 이 route는 호스트 이름을 지정하지 않고
`/`에 일치하므로 나머지 요청을 모두 받는 이런 route는 Gateway당 하나만 둘 수 있습니다.
Gateway 하나에서 모델을 여러 개 제공하려면 AIGatewayRoute에 `hostnames`를
지정하거나 일치 조건을 더 구체적으로 설정해야 합니다. 이 튜토리얼에서는 모델을
하나만 사용하므로 해당 설정은 다루지 않습니다.

이제 Gateway의 루트에서도 모델에 접속할 수 있습니다. 함수가 새 주소를 사용하도록
설정하고 이번에는 키 없이 요청을 보냅니다.

```bash run
LLM_URL=$GATEWAY_ROOT
ask "" "$LONG"
```

```bash verify retry=6 delay=5
out=$(ask "" "$LONG"); echo "$out"
target=$(kubectl get securitypolicy llm-api-key-auth -n "$NS" \
  -o jsonpath='{.spec.targetRefs[0].name}' 2>/dev/null || true)
if [ "$target" = demo-model-ai-route ]; then
  echo "$out" | grep '^HTTP/1.1 401' >/dev/null
else
  echo "$out" | grep '^HTTP/1.1 200 OK  tokens=52 ' >/dev/null
fi
```

```text
HTTP/1.1 200 OK  tokens=52
```

경로 접두사나 키 없이도 같은 모델이 `<gateway>/v1/completions`에서 응답합니다.
6단계에서 중요한 점은 정책이 특정 route 하나에 연결된다는 것입니다. 기존 route에
적용한 보호 정책은 새 route에 적용되지 않습니다. (6단계를 마친 뒤 이 단계로
돌아오면 401 응답이 나오고, 이 경우에도 확인을 통과합니다.)

## 5단계 서비스에 새 route 연결

LLMInferenceService는 여전히 기존 route의 소유자입니다. 서비스를
수정해 새 route를 사용하게 합니다. 두 번째 매니페스트는 첫 번째 매니페스트에서
`router` 부분만 바꾼 것입니다.

```bash run
diff manifests/llmisvc-cpu.yaml manifests/llmisvc-cpu-ai-route.yaml || true
```

```text
12,13c12,21
<     route: {}
<     gateway: {}
---
>     # Instead of "route: {}" (create an HTTPRoute for me): use this route.
>     route:
>       http:
>         refs:
>           - name: demo-model-ai-route
>     # A service that brings its own route must also name its Gateway.
>     gateway:
>       refs:
>         - name: kserve-ingress-gateway
>           namespace: kserve
```

`route.http.refs`에는 다른 구성 요소가 관리하는 HTTPRoute의 이름을 지정합니다.
여기서는 AIGatewayRoute가 만든 HTTPRoute를 지정합니다. `gateway` 설정도 함께
바꿔야 합니다. 다른 구성 요소가 관리하는 route를 참조하면서 `gateway: {}`를 그대로 두면
KServe의 어드미션 웹훅이 서비스를 거부합니다. 아래 확인 명령은 그 설정을 실제로
적용하지 않고 서버에서 검증해 어떤 응답이 오는지 보여 줍니다.

```bash verify
out=$(sed '/^    gateway:$/,/^          namespace: kserve$/c\    gateway: {}' manifests/llmisvc-cpu-ai-route.yaml \
  | kubectl apply --dry-run=server -n "$NS" -f - 2>&1 || true)
echo "$out"
echo "$out" | grep "cannot be used with a managed gateway" >/dev/null
```

```text
The LLMInferenceService "demo-model" is invalid: spec.router.route.http.refs: Invalid value: [{"name":"demo-model-ai-route"}]: unsupported configuration: custom HTTP routes ('spec.router.route.http.refs') cannot be used with a managed gateway ('spec.router.gateway'); either remove 'spec.router.route.http.refs' or set 'spec.router.gateway.refs'
```

`route`를 아예 생략해도 서비스가 `Ready` 상태가 되지 않습니다. 이 경우 KServe는
route를 만들지 않으며, 서비스 자체 route를 바탕으로 연결할 Gateway도 찾을 수
없습니다(KServe 소스의 `pkg/controller/v1alpha2/llmisvc/router_discovery.go`).
route를 명시적으로 참조하면 서비스 구성과 상태 정보를 모두 정상적으로 유지할 수
있습니다.

두 변경 사항이 들어 있는 매니페스트를 적용합니다.

<details>
<summary>manifests/llmisvc-cpu-ai-route.yaml</summary>

<!-- tut:include manifests/llmisvc-cpu-ai-route.yaml -->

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
    # Instead of "route: {}" (create an HTTPRoute for me): use this route.
    route:
      http:
        refs:
          - name: demo-model-ai-route
    # A service that brings its own route must also name its Gateway.
    gateway:
      refs:
        - name: kserve-ingress-gateway
          namespace: kserve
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

```bash run
kubectl apply -n "$NS" -f manifests/llmisvc-cpu-ai-route.yaml
```

아래 명령으로 세 가지를 확인합니다. 서비스가 `Ready` 상태를 유지하고, KServe가
기존에 만들었던 route를 삭제하며, 서비스 상태에 표시되는 URL이 Gateway의 루트로
바뀝니다.

```bash verify retry=12 delay=5
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=60s
kubectl get httproute -n "$NS" -o name
test "$(kubectl get httproute -n "$NS" -o name)" = httproute.gateway.networking.k8s.io/demo-model-ai-route
url=$(kubectl get llminferenceservice demo-model -n "$NS" -o jsonpath='{.status.url}'); echo "status.url: $url"
echo "$url" | grep -E '^https?://[^/]+/$' >/dev/null
```

```text
llminferenceservice.serving.kserve.io/demo-model condition met
httproute.gateway.networking.k8s.io/demo-model-ai-route
status.url: http://172.18.0.5/
```

이 변경으로 Gateway 뒤에서 재시작된 구성 요소는 없습니다. vLLM Pod와 스케줄러
Pod는 1단계에서 띄운 Pod입니다. 두 Pod의 시작 시각을 AIGatewayRoute 생성
시각과 비교합니다.

```bash verify
kubectl get pods -n "$NS" \
  -o jsonpath='{range .items[*]}{.status.startTime}{"  "}{.metadata.name}{"\n"}{end}'
r=$(kubectl get aigatewayroute demo-model-ai-route -n "$NS" -o jsonpath='{.metadata.creationTimestamp}')
echo "$r  aigatewayroute/demo-model-ai-route"
newest=$(kubectl get pods -n "$NS" -o jsonpath='{range .items[*]}{.status.startTime}{"\n"}{end}' | sort | tail -n 1)
test "$newest" \< "$r"
```

```text
2026-11-30T14:48:21Z  demo-model-kserve-6bffc844f9-p2s2v
2026-11-30T14:48:21Z  demo-model-kserve-router-scheduler-56ccbbcf98-dbr5n
2026-11-30T14:52:43Z  aigatewayroute/demo-model-ai-route
```

이제 기존 route는 사라졌습니다. `/<namespace>/<name>` 접두사가 있는 이전 URL을
전담하는 route가 없으므로 해당 요청은 나머지 요청을 모두 받는 route로 넘어갑니다. sidecar는 이 route로
들어오는 요청도 모두 먼저 확인합니다. sidecar가 처리할 수 있는 경로는 루트 바로
아래의 `/v1/completions`처럼 OpenAI API에 정의된 경로뿐입니다. 그 외 경로로
요청하면 sidecar가 직접 404를 반환합니다.

```bash verify retry=6 delay=5
old=$(curl -s -w ' %{http_code}' --max-time 30 "${GATEWAY_URL}/v1/completions" \
  -H 'Content-Type: application/json' -H 'x-api-key: demo-gold-key-12345' \
  -d '{"model":"facebook/opt-125m","prompt":"Hi","max_tokens":1}')
echo "old URL: $old"
echo "$old" | grep ' 404$' >/dev/null
```

```text
old URL: unsupported path: /llmisvc-aigateway-route/demo-model/v1/completions 404
```

이렇게 변경하면 서비스 호출자도 새 URL로 전환해야 하므로 전환을 계획에
포함합니다. (이 요청은 유효한 키를 보내므로 6단계 이후에도 응답은 404입니다.)

지금까지 확인한 두 주소 중 `status.url`은 Gateway의 LoadBalancer Service 주소입니다.
`$GATEWAY_ROOT`는 노드 주소에 같은 Service의 NodePort를 붙인 주소입니다. 두 주소
모두 같은 프록시로 연결됩니다. 이 튜토리얼에서는 Kind가 실행되는 모든 환경에서
접속할 수 있는 두 번째 주소를 사용합니다. 호출자가 바꿔야 하는 부분은 URL
경로입니다. `/<namespace>/<name>` 접두사를 빼고 루트 바로 아래의
`/v1/completions`를 사용합니다.

## 6단계 새 route에는 API 키 검사를 따로 연결해야 함

4단계에서 새 route가 키 없이도 응답하는 것을 확인했습니다. 지금도 키 없이 응답하며,
현재 모델에 접속할 수 있는 유일한 route입니다. route 이름을 지정해 API 키 검사
정책을 연결합니다.

<details open>
<summary>manifests/security-policy.yaml</summary>

<!-- tut:include manifests/security-policy.yaml -->

```yaml
# API key check for every request of the route the AIGatewayRoute created.
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: SecurityPolicy
metadata:
  name: llm-api-key-auth
spec:
  targetRefs:
    - group: gateway.networking.k8s.io
      kind: HTTPRoute
      name: demo-model-ai-route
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
    # The client ID of the key (gold, silver, bronze) goes on as this header;
    # the rate limit rules select on it.
    forwardClientIDHeader: x-user-tier
    # Remove the API key before the request goes on to the model.
    sanitize: true
```

<!-- /tut -->

</details>

```bash run
kubectl apply -n "$NS" -f manifests/security-policy.yaml
```

이제 프록시는 이 route로 들어오는 모든 요청에서 `x-api-key` 헤더를 확인합니다.
Secret 세 개 중 어느 곳에도 해당 키가 없으면 401을 반환합니다. 키가 있으면
`x-user-tier` 헤더에 그 키의 클라이언트 ID를 넣습니다. 정책이 수락된 뒤 프록시에
반영되기까지 잠시 걸리므로 확인을 재시도합니다.

```bash verify retry=6 delay=5
kubectl get securitypolicy llm-api-key-auth -n "$NS" \
  -o jsonpath='{.status.ancestors[0].conditions[?(@.type=="Accepted")].status}{"\n"}' | grep True
none=$(ask "" "$SHORT"); gold=$(ask demo-gold-key-12345 "$SHORT")
echo "no key:   $none"
echo "gold key: $gold"
echo "$none" | grep '^HTTP/1.1 401' >/dev/null
echo "$gold" | grep '^HTTP/1.1 200 OK  tokens=3 ' >/dev/null
```

```text
True
no key:   HTTP/1.1 401 Unauthorized  tokens=
gold key: HTTP/1.1 200 OK  tokens=3
```

거부된 요청은 모델까지 도달하지 않고 프록시가 응답합니다. 그래서 응답에 `usage`가
없고 출력의 `tokens=` 뒤도 비어 있습니다.

## 7단계 등급마다 두 가지 한도 설정

이제 한도를 설정합니다. BackendTrafficPolicy 하나에 등급별로 두 개씩, 총 여섯
개의 규칙을 넣습니다.

<details open>
<summary>manifests/rate-limit-policy.yaml</summary>

<!-- tut:include manifests/rate-limit-policy.yaml -->

```yaml
# Two budgets per tier on the route of the AIGatewayRoute: requests a minute
# and tokens a minute. A request must fit both.
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: BackendTrafficPolicy
metadata:
  name: llm-tier-rate-limit
spec:
  targetRefs:
    - group: gateway.networking.k8s.io
      kind: HTTPRoute
      name: demo-model-ai-route
  rateLimit:
    type: Global
    global:
      rules:
        # Requests a minute: every request costs 1 (the default cost).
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
        # Tokens a minute. "requests" is the size of the budget; the cost
        # says what one request takes from it: nothing when it arrives, and
        # the tokens the sidecar counted when the answer has gone out.
        - clientSelectors:
            - headers:
                - name: x-user-tier
                  value: gold
          limit:
            requests: 5000
            unit: Minute
          cost:
            request:
              from: Number
              number: 0
            response:
              from: Metadata
              metadata:
                namespace: io.envoy.ai_gateway
                key: llm_total_token
        - clientSelectors:
            - headers:
                - name: x-user-tier
                  value: silver
          limit:
            requests: 1000
            unit: Minute
          cost:
            request:
              from: Number
              number: 0
            response:
              from: Metadata
              metadata:
                namespace: io.envoy.ai_gateway
                key: llm_total_token
        - clientSelectors:
            - headers:
                - name: x-user-tier
                  value: bronze
          limit:
            requests: 300
            unit: Minute
          cost:
            request:
              from: Number
              number: 0
            response:
              from: Metadata
              metadata:
                namespace: io.envoy.ai_gateway
                key: llm_total_token
```

<!-- /tut -->

</details>

| 등급 | 분당 요청 수 | 분당 토큰 수 |
|---|---|---|
| gold | 100 | 5000 |
| silver | 30 | 1000 |
| bronze | 10 | 300 |

앞의 세 규칙은 일반적인 요청 수 제한입니다. 뒤의 세 규칙도 구성이 거의 같습니다.
한도 필드 이름은 그대로 `requests`지만 `cost` 블록이 집계 대상을 바꿉니다.

- `cost.request`는 요청이 들어올 때 한도에서 차감할 양을 지정합니다. 여기서는
  0입니다. 이 시점에는 응답에 토큰이 몇 개 들지 알 수 없으므로 차감하는 양은
  없습니다. 프록시는 토큰이 남아 있는지만 확인합니다.
- `cost.response`는 응답을 보낸 뒤 한도에서 차감할 양을 지정합니다. sidecar가
  저장한 값이며, 키는 4단계의 `llmRequestCosts`에서 정한 `llm_total_token`입니다.
  `io.envoy.ai_gateway`는 sidecar가 값을 기록하는 Envoy의 요청별 메타데이터
  영역입니다.

그래서 route를 바꿔야 했습니다. KServe가 자체 생성한 HTTPRoute의 요청 처리
흐름에는 sidecar가 없습니다. 해당 메타데이터를 기록하는 구성 요소가 없으므로 이런
규칙을 적용해도 토큰 사용량을 차감할 수 없습니다.

```bash run
kubectl apply -n "$NS" -f manifests/rate-limit-policy.yaml
```

```bash verify retry=12 delay=5
kubectl get backendtrafficpolicy llm-tier-rate-limit -n "$NS" \
  -o jsonpath='{.status.ancestors[0].conditions[?(@.type=="Accepted")].status}{"\n"}' | grep True
out=$(ask demo-gold-key-12345 "$SHORT"); echo "$out"
echo "$out" | grep 'x-ratelimit-limit: 100, 100;w=60, 5000;w=60' >/dev/null
```

```text
True
HTTP/1.1 200 OK  tokens=3  x-ratelimit-limit: 100, 100;w=60, 5000;w=60 x-ratelimit-remaining: 99
```

이제 `gold` 등급 요청의 응답에는 해당 등급의 두 한도가 모두 표시됩니다.
`100;w=60`은 60초 구간에 요청 100건, `5000;w=60`은 같은 구간에 토큰
5000개를 뜻합니다. 헤더에는 어느 쪽이 요청 수이고 어느 쪽이 토큰 수인지
표시되지 않으므로 정책에서 확인합니다. 목록 앞의 첫 번째 숫자는 이 호출자에게
남은 양이 가장 적은 쪽의 한도입니다. 남은 요청 수와 토큰 수는 단위 구분 없이
숫자만 비교합니다. `x-ratelimit-remaining`에는 그 한도에서 남은 양이 표시됩니다.
여기서는 요청 한도 100건에서 이번 요청 한 건을 뺀 99건입니다. 남은 요청 99건이
남은 토큰 4997개보다 숫자가 작기 때문입니다. (세 번째 헤더인
`x-ratelimit-reset`은 해당 한도의 1분 구간이 끝날 때까지 남은 초를 표시합니다.)

정책에서 `type: Global`을 지정하면 호출량 제한 서비스가 모든 프록시 Pod에서
공유하는 카운터를 관리합니다. 차감량에는 전체 토큰 수 외에 다른 값도 쓸 수
있습니다. 키를 `llm_output_token`으로 지정하면 모델이 생성한 토큰만,
`llm_input_token`으로 지정하면 모델이 읽은 토큰만 차감합니다.

## 8단계 요청 수 한도보다 토큰 한도 먼저 소진하기

`bronze` 등급의 한도는 분당 요청 10건과 토큰 300개입니다. 긴 프롬프트를 보내는
요청 한 건에 토큰 52개가 들므로 여섯 건이면 312개를 사용합니다. `bronze` 키로
긴 프롬프트를 담은 요청을 여덟 건 보냅니다.

```bash run
for i in 1 2 3 4 5 6 7 8; do echo "$i  $(ask demo-bronze-key-11111 "$LONG")"; done
```

```text
1  HTTP/1.1 200 OK  tokens=52  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 9
2  HTTP/1.1 200 OK  tokens=52  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 8
3  HTTP/1.1 200 OK  tokens=52  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 7
4  HTTP/1.1 200 OK  tokens=52  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 6
5  HTTP/1.1 200 OK  tokens=52  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 5
6  HTTP/1.1 200 OK  tokens=52  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 4
7  HTTP/1.1 429 Too Many Requests  tokens=  x-ratelimit-limit: 300, 10;w=60, 300;w=60 x-ratelimit-remaining: 0
8  HTTP/1.1 429 Too Many Requests  tokens=  x-ratelimit-limit: 300, 10;w=60, 300;w=60 x-ratelimit-remaining: 0
```

출력을 한 줄씩 살펴봅니다.

- 첫 번째부터 다섯 번째까지 요청 다섯 건이 토큰 260개를 사용합니다. 각 요청은
  토큰이 남아 있을 때 들어오고, 응답을 보낸 뒤 토큰 52개씩 차감됩니다.
- 여섯 번째 요청이 들어올 때는 토큰이 40개 남아 있습니다. 실제로 사용할 양보다
  적지만 모델이 응답하기 전에는 이를 알 수 없습니다. 요청은 통과해 응답을 받고,
  토큰 52개가 차감됩니다. 누적 사용량은 312개로 한도를 넘습니다. 요청을 하나씩
  보내면 마지막으로 통과한 요청이 쓴 토큰 중 일부만 한도를 초과합니다. 요청을
  동시에 보내면 아직 토큰이 남아 있는 동안 들어온 요청이 모두 통과하므로 초과량이
  더 커질 수 있습니다. 응답을 보낸 뒤 차감하기 때문에 생기는 동작이며, 여기서는
  동시 요청의 초과량을 측정하지 않습니다.
- 일곱 번째 요청은 요청 수 한도 10건에 아직 도달하지 않았지만 남은 토큰이 없어
  429 응답을 받습니다. `x-ratelimit-limit`의 첫 번째 숫자가 10에서 300으로
  바뀌고 `x-ratelimit-remaining`은 0입니다. 이제 남은 양이 가장 적은 쪽은
  토큰 300개 한도이며, 토큰을 모두 썼습니다.
- 여섯 번째 요청까지 헤더는 요청 수 한도의 잔량만 표시했습니다(9건, 8건, ... 4건).
  남은 토큰 수가 항상 더 큰 숫자였기 때문입니다. 예를 들어 여섯 번째 요청에서는
  40개와 4건을 비교했습니다. 호출자는 토큰 한도가 거의 소진되어야 이 헤더에서
  토큰 한도의 잔량을 볼 수 있습니다. 그전에 남은 양을 알려면 각 응답의
  `usage.total_tokens`를 합산합니다.

여기서는 응답을 한 번에 받는 일반 요청을 사용합니다. 스트리밍 응답은 이
튜토리얼에서 다루지 않습니다.

집계는 매분 0초부터 새로 시작합니다. 분이 바뀌기 직전에 여덟 건을 보내기 시작하면
도중에 집계가 다시 시작되어 결과가 달라집니다. `bronze` 등급이 이번 1분 구간의
요청 수 한도나 토큰 한도 중 하나라도 이미 소진했다면 모든 줄에 429가 표시됩니다. 다음 구간이 시작될 때까지
기다렸다가 블록을 다시 실행합니다. 확인 명령도 이를 자동으로 처리합니다. 긴
프롬프트로 요청을 보내다가 거부 응답이 오면 멈춥니다. 여덟 건 안에 거부가 발생하고
응답에 토큰 300개 한도가 표시되는지 확인합니다. 조건을 충족하지 않으면 20초 뒤에
다시 시도합니다.

```bash verify retry=5 delay=20
n=0; out=
for i in 1 2 3 4 5 6 7 8; do
  out=$(ask demo-bronze-key-11111 "$LONG"); n=$i
  echo "$out" | grep '^HTTP/1.1 429' >/dev/null && break
done
echo "request $n: $out"
echo "$out" | grep '^HTTP/1.1 429 .*x-ratelimit-limit: 300, ' >/dev/null
```

```text
request 1: HTTP/1.1 429 Too Many Requests  tokens=  x-ratelimit-limit: 300, 10;w=60, 300;w=60 x-ratelimit-remaining: 0
```

위 반복문 직후에는 확인용 첫 요청부터 거부되므로 `request 1`이 표시됩니다.
막 시작된 1분 구간에서 확인하면 일곱 번째 요청이 거부됩니다.

카운터는 Redis에 저장하며 규칙과 1분 구간의 조합마다 키를 하나씩 사용합니다.
이 route에 해당하는 키와 값을 출력합니다. 값이 먼저 나오고, 뒤에 나오는 키 끝부분에는
규칙 번호와 해당 분이 시작된 시각을 초 단위로 표시합니다.

```bash run
kubectl exec -n redis-system deploy/redis -- sh -c \
  'for k in $(redis-cli --scan --pattern "*demo-model-ai-route*"); do echo "rule ${k##*_rule-}  =  $(redis-cli get "$k")"; done' | sort
```

```text
rule 0-match-0_1796050380  =  1
rule 2-match-0_1796050380  =  9
rule 3-match-0_1796050380  =  3
rule 5-match-0_1796050380  =  312
```

규칙 번호는 정책에 나온 순서대로 0부터 붙습니다. 규칙 2는 `bronze` 등급의 요청 수를
셉니다. 반복문에서 보낸 여덟 건에 확인용 요청 한 건을 더해 9건입니다. 호출량 제한에
걸려 거부된 요청도 집계에 포함됩니다. (호출자가 계속 재시도하면 카운터가 10을
훨씬 넘어가고 해당 분이 끝날 때까지 계속 거부됩니다. API 키 검사에서 401로 막힌
요청은 이 단계까지 오지 않으므로 집계에 포함되지 않습니다.) 규칙 5는 `bronze`
등급의 토큰 수를 셉니다. 응답 여섯 개의 `usage.total_tokens`를 더한 값과 토큰
하나까지 정확히 일치하는 312개입니다. 규칙 0과 3에는 7단계에서 보낸 `gold` 등급의
요청 1건과 토큰 3개가 각각 기록되어 있습니다. (실행 도중 분이 바뀌면 더 많은 줄이
표시됩니다. `_` 뒤의 숫자는 해당 분이 시작된 시각을 초 단위로 나타냅니다.) 호출량
제한 서비스는 응답을 직접 읽지 않습니다. sidecar가 읽은 토큰 수를 프록시가
서비스에 전달했습니다. 아래 명령은 `bronze` 등급의 토큰 카운터에 300개 이상이
기록되어 있는지 확인합니다.

```bash verify retry=5 delay=20
for i in 1 2 3 4 5 6 7 8; do
  ask demo-bronze-key-11111 "$LONG" | grep '^HTTP/1.1 429' >/dev/null && break
done
vals=$(kubectl exec -n redis-system deploy/redis -- sh -c \
  'for k in $(redis-cli --scan --pattern "*demo-model-ai-route*rule-5-match-0_*"); do redis-cli get "$k"; done')
echo "bronze token counters: $(echo $vals)"
echo "$vals" | grep -E '^(3[0-9][0-9]|[4-9][0-9][0-9])$' >/dev/null
```

다른 등급에는 별도의 카운터가 있습니다. `bronze` 등급의 요청이 거부되는 동안에도
`gold` 등급의 요청은 긴 프롬프트를 담아도 통과합니다.

```bash verify
out=$(ask demo-gold-key-12345 "$LONG"); echo "$out"
echo "$out" | grep '^HTTP/1.1 200 OK  tokens=52 ' >/dev/null
```

## 9단계 토큰 한도보다 요청 수 한도 먼저 소진하기

짧은 프롬프트를 사용하면 요청 수 한도가 먼저 소진됩니다. 토큰 3개씩 쓰는 요청
열 건을 보내도 총 30개로 토큰 한도의 10분의 1만 사용합니다. 먼저 다음 분이
시작될 때까지 기다립니다. 확인 명령은 `bronze` 등급의 요청이 다시 통과할 때까지
짧은 프롬프트로 요청을 보냅니다. 기다리는 시간은 최대 1분입니다.

```bash verify retry=8 delay=10
out=$(ask demo-bronze-key-11111 "$SHORT"); echo "$out"
echo "$out" | grep '^HTTP/1.1 200' >/dev/null
```

이어서 짧은 프롬프트를 담은 요청을 열두 건 보냅니다.

```bash run
for i in $(seq 1 12); do echo "$i  $(ask demo-bronze-key-11111 "$SHORT")"; done
```

```text
1  HTTP/1.1 200 OK  tokens=3  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 8
...
9  HTTP/1.1 200 OK  tokens=3  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 0
10  HTTP/1.1 429 Too Many Requests  tokens=  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 0
11  HTTP/1.1 429 Too Many Requests  tokens=  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 0
12  HTTP/1.1 429 Too Many Requests  tokens=  x-ratelimit-limit: 10, 10;w=60, 300;w=60 x-ratelimit-remaining: 0
```

여기서는 아홉 건이 통과합니다. 위에서 보낸 확인용 요청이 이번 분의 첫 번째 요청이어서
이미 한 건을 썼기 때문입니다. 거부될 때 토큰은 약 270개가 남아 있습니다.
`x-ratelimit-limit`의 첫 번째 숫자는 요청 한도인 10이고, 남은 요청 수는 0건입니다.
요청은 두 한도에 모두 여유가 있어야 통과하며, 어느 쪽이든 먼저 소진되면 거부됩니다.
(같은 1분 구간에 두 한도를 모두 소진하면 헤더에는 둘 중 하나가 표시됩니다. 그때는 이
값만으로 어느 한도가 먼저 소진됐는지나 어느 한도 때문에 거부됐는지 단정할 수 없습니다.) 아래 명령은 짧은
프롬프트로 요청을 반복해서 보내고, 거부 응답에 요청 10건 한도가 표시되는지
확인합니다.

```bash verify retry=5 delay=20
n=0; out=
for i in $(seq 1 12); do
  out=$(ask demo-bronze-key-11111 "$SHORT"); n=$i
  echo "$out" | grep '^HTTP/1.1 429' >/dev/null && break
done
echo "request $n: $out"
echo "$out" | grep '^HTTP/1.1 429 .*x-ratelimit-limit: 10, ' >/dev/null
```

## 정리

공유 Gateway를 원래 상태로 돌려놓기 위해 이 튜토리얼에서 만든 리소스를 정해진
순서대로 삭제합니다. 정책과 키를 먼저 삭제한 뒤 서비스, AIGatewayRoute 순으로
삭제합니다. Gateway에서 마지막 AIGatewayRoute를 삭제하면 AI Gateway 컨트롤러가
sidecar 없이 프록시를 한 번 더 재시작합니다. 아래 블록의 마지막 부분은 이
작업이 끝날 때까지 기다립니다. Envoy Gateway의 설정과 Redis는
llmisvc-traffic-control과 같은 방식으로 제거합니다. 정리 작업을 두 번 실행할 수
있도록 호출량 제한 설정은 남아 있을 때만 제거합니다.

```bash cleanup
kubectl delete -n "$NS" -f manifests/rate-limit-policy.yaml -f manifests/security-policy.yaml \
  -f manifests/api-keys.yaml --ignore-not-found
kubectl delete llminferenceservice demo-model -n "$NS" --ignore-not-found --wait=true
kubectl delete -n "$NS" -f manifests/aigateway-route.yaml --ignore-not-found
kubectl delete namespace "$NS" --ignore-not-found
# 호출량 제한 설정은 남아 있을 때만 제거합니다. 다시
# "=null"로 업그레이드하면 구성에 "rateLimit: null" 줄이 남습니다.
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
for i in $(seq 1 36); do
  left=$(kubectl get pods -n envoy-gateway-system \
    -l gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway \
    -o jsonpath='{range .items[*]}{.spec.initContainers[*].name}{"\n"}{end}' | grep -c ai-gateway-extproc || true)
  [ "$left" = 0 ] && break
  sleep 5
done
kubectl rollout status deployment -n envoy-gateway-system \
  -l gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway --timeout=180s
```

Kind 클러스터 자체는 이 환경의 튜토리얼들이 공유합니다. 클러스터 사용을 마쳤으면 환경의 `teardown.sh`로 클러스터를 삭제합니다.

## 배운 내용

- 요청 수 한도는 모델의 작업량과 관계없이 호출 횟수를 셉니다. 여기서 같은 모델에
  보낸 두 요청은 각각 토큰 3개와 52개를 사용했습니다. 실제 토큰 사용량은 응답의
  `usage` 필드에서만 확인할 수 있습니다.
- AIGatewayRoute를 사용하면 Gateway가 이 필드를 읽습니다. 컨트롤러가 Gateway의
  프록시 Pod에 `ai-gateway-extproc` sidecar를 추가하고 같은 이름의 HTTPRoute를
  만듭니다. 모델과 스케줄러는 그대로 동작합니다.
- LLMInferenceService에 `route.http.refs`와 `gateway.refs`를 함께 지정하면 이
  route를 사용할 수 있습니다. KServe가 기존에 만들었던 route를 삭제하고 서비스 URL은
  Gateway 루트로 바뀝니다. 서비스의 Pod는 재시작하지 않습니다. 정책은 이름으로
  지정한 route에 연결되므로 새 route 자체에 SecurityPolicy를 적용하기 전까지는
  키 없이 접근할 수 있습니다.
- 토큰 한도는 `cost`를 지정한 호출량 제한 규칙입니다. 요청이 들어올 때는 0개를
  차감하고, 응답을 보낸 뒤 sidecar가 기록한 `llm_total_token`만큼 차감합니다.
  한도를 넘기는 요청까지는 응답을 받습니다. 여기서는 토큰 300개 한도에서 312개를
  사용한 뒤 그다음 요청이 429 응답을 받았습니다.
- 두 한도가 있으면 요청은 양쪽 모두에 여유가 있어야 통과합니다.
  `x-ratelimit-limit`의 첫 번째 숫자는 남은 양이 가장 적은 쪽의 한도이고,
  `x-ratelimit-remaining`은 그 한도에서 남은 양입니다. 429 응답에서 첫 번째
  숫자는 토큰을 다 썼을 때 300, 요청 수 한도가 소진됐을 때 10이었습니다. 헤더에서
  한 번에 확인할 수 있는 잔량은 한쪽뿐이므로 호출자는 `usage`를 읽어 토큰
  사용량을 직접 추적합니다.
