<!-- tut-translation source=README.md sha=c2b0bf899995 -->
# 어느 구간에서 시간이 걸릴까요? - Gateway에서 모델까지 요청 추적하기

<!-- tut:header -->

<!-- tutorial.yaml에서 `./tut sync`로 생성됨 — 직접 수정하지 마세요. -->
> **상태:** 🚧 작성 중 · **검증된 KServe:** v0.20.0 · **환경:** [`kind-kserve/v1`](../../envs/kind-kserve/v1/) · **GPU:** 불필요
>
> 🌐 [English](README.md)

<!-- /tut -->

LLMInferenceService 요청은 응답을 받기까지 세 프로그램을 거칩니다. Gateway의 Envoy 프록시, 요청을 보낼 Pod를 고르는 스케줄러(EPP), 그리고 vLLM입니다. 응답이 느리면 메트릭은 *느렸다는 사실*을 알려 줍니다. **trace**는 *어디서* 시간이 걸렸는지 보여 줍니다. 요청이 거치는 각 프로그램은 그 요청을 처리하면서 한 일과 걸린 시간을 기록합니다. 기록 하나를 **span**이라고 하며, 한 요청의 span을 모으면 그 요청의 trace가 됩니다. 이 튜토리얼에서는 세 프로그램의 span을 Grafana Tempo에 저장해 하나의 trace로 묶고, 요청 처리의 어느 구간에서 시간이 걸렸는지 살펴봅니다.

> **핵심 질문** - 요청 하나를 처리하는 데 0.9초가 걸렸습니다.
> Gateway, 스케줄러, 모델에서는 각각 얼마나 걸렸을까요?

이 튜토리얼에서 배우는 내용은 다음과 같습니다.

- trace가 어떻게 구성되는지 살펴봅니다. 각 프로그램은 자체 span을 기록해 같은 저장소로 직접 보냅니다. HTTP 헤더 `traceparent`를 통해 프로그램 사이에서 전달되는 공통 trace ID가 있어야 span이 하나의 trace로 묶입니다.
- Gateway에서 추적을 설정하는 방법을 알아봅니다. EnvoyProxy 객체를 Gateway 하나에 연결하면 실행 중인 프록시가 재시작 없이 설정을 반영합니다.
- Gateway의 span을 읽고, 그중 16개가 같은 내용을 기록하는 이유를 알아봅니다.
- LLMInferenceService의 `spec.tracing`이 하는 일을 살펴봅니다. KServe가 스케줄러와 vLLM에 추적 플래그와 환경 변수를 전달하면 두 프로그램이 모두 재시작합니다.
- 각 프로그램이 어느 trace를 이어받는지 확인합니다. vLLM은 Gateway의 trace를, 스케줄러는 호출자의 trace만 이어받습니다. 호출자가 직접 `traceparent`를 보내면 세 프로그램의 span이 하나의 trace로 모입니다.
- 시간이 어느 구간에서 걸리는지 확인합니다. vLLM의 span에는 대기열에서 기다린 시간, 첫 토큰까지 걸린 시간, 답변을 생성하는 데 걸린 시간이 담깁니다.
- vLLM이 자체 시작 과정도 단계별로 추적하는 것을 확인합니다. Pod가 준비되기까지 오래 걸릴 때 이 trace를 살펴봅니다.

<a href="images/tracing-overview.svg" target="_blank"><img src="images/tracing-overview.svg" width="720" alt="traceparent 헤더가 있는 요청이 Gateway의 Envoy 프록시에 들어옵니다. 프록시는 스케줄러(EPP)에 어느 Pod로 보낼지 묻고, 자신이 만든 traceparent 헤더를 붙여 vLLM에 요청을 보냅니다. 세 프로그램은 각각 tracing 네임스페이스의 Grafana Tempo로 span을 직접 보냅니다. 프록시는 Gateway에 연결된 EnvoyProxy 객체의 설정을 따르고, 스케줄러와 vLLM은 LLMInferenceService의 spec.tracing 설정을 따릅니다. Tempo는 trace ID가 같은 span을 묶습니다. Grafana와 kubectl은 Tempo에서 이 span을 조회합니다."></a>

그림을 클릭하면 원래 크기로 열립니다. 실선 화살표는 요청의 경로를, 점선 화살표는 span이 Tempo로 전달되는 경로를 나타냅니다.

이 구성에서는 요청 하나당 스케줄러를 16번 호출합니다. 3단계에서 그 이유를 간단히 설명합니다. ([LLMInferenceService 요청 흐름](../llmisvc-request-flow/)에서는 어떤 설정에서 비롯되는지 보여 줍니다.) 여기서는 16번의 호출을 span으로 확인합니다.

## 0단계: 환경 준비

KServe의 LLMInferenceService와 Gateway 구성 요소를 갖춘 Kind 클러스터를 준비하고, 아래 단계에서 쓸 네임스페이스를 만듭니다. 자세한 환경 구성은 위 링크에서 확인할 수 있습니다. 이 단계는 다시 실행해도 됩니다.

<!-- tut:setup -->

```bash run
# Generated from tutorial.yaml by `./tut sync` — do not edit by hand.
export KSERVE_VERSION="${KSERVE_VERSION:-v0.20.0}"
export NS="${NS:-llmisvc-tracing}"
export REPO_ROOT="$(git rev-parse --show-toplevel)"
source "$REPO_ROOT/tools/local-config.sh"   # your settings in .tut.env, if any
export TUT_LIB="$REPO_ROOT/lib"
# pinned CLI tools of the environment, for this shell only
export PATH="$REPO_ROOT/.tools/kind/v0.30.0:$REPO_ROOT/.tools/kubectl/v1.34.13:$REPO_ROOT/.tools/helm/v3.16.3:$REPO_ROOT/.tools/cloud-provider-kind/v0.12.0:$PATH"
# what this tutorial needs from the environment (env_options in tutorial.yaml)
TUT_ENV_TYPES=llmisvc TUT_ENV_MODE=standard TUT_ENV_KEDA=false "$REPO_ROOT/envs/kind-kserve/v1/setup.sh"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
cd "$REPO_ROOT/tutorials/llmisvc-tracing"
```

<!-- /tut -->

## 1단계: LLMInferenceService 배포

다른 LLMInferenceService 튜토리얼에서 사용하는 서비스로 시작합니다. vLLM Pod 하나가 CPU에서 `facebook/opt-125m` 모델을 제공합니다. UI에서 LLMInferenceService 학습 경로를 따라 진행 중이라면 그 경로의 모든 튜토리얼이 네임스페이스 하나를 공유하므로 서비스가 이미 실행 중입니다. 이 경우 이 단계를 건너뜁니다.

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

서비스가 `Ready` 상태가 될 때까지 기다립니다. 모델을 다운로드하고 CPU에서 vLLM을 시작하는 데 몇 분이 걸립니다.

```bash verify retry=30 delay=10
# 두 번째 실행에서는 서비스에 4단계의 Pod가 남아 있습니다.
# 이 매니페스트가 Deployment에 반영되고 Pod가 교체될 때까지 기다립니다.
[ -z "$(kubectl get deployment demo-model-kserve -n "$NS" \
  -o jsonpath='{.spec.template.spec.containers[0].args}' | grep -e '--otlp-traces-endpoint' || true)" ]
kubectl rollout status deployment/demo-model-kserve-router-scheduler -n "$NS" --timeout=300s
kubectl rollout status deployment/demo-model-kserve -n "$NS" --timeout=900s
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=900s
```

이 매니페스트에는 추적 설정이 없으며, 클러스터에서도 아직 span을 수집하지 않습니다.

## 2단계: trace 저장소 준비

요청을 처리하는 각 프로그램은 span을 자체 보관하지 않고 OpenTelemetry 프로토콜(OTLP)로 수집기에 보냅니다. 따라서 먼저 span을 받을 곳이 필요합니다. [Grafana Tempo](https://grafana.com/oss/tempo/)는 span을 받아 저장하고 trace ID가 같은 span을 묶습니다. 전용 네임스페이스 `tracing`에 Tempo Pod 하나를 배포하고, 9단계에서 브라우저로 trace를 볼 수 있도록 Grafana도 함께 설치합니다. Grafana는 NodePort 30093으로 노출되므로 작업 중인 컴퓨터에서 접속할 수 있습니다.

```bash run
kubectl apply -f manifests/tempo.yaml -f manifests/grafana.yaml
kubectl rollout status deployment/tempo deployment/grafana -n tracing --timeout=300s
```

<details>
<summary>manifests/tempo.yaml</summary>

<!-- tut:include manifests/tempo.yaml -->

```yaml
# Grafana Tempo as one Pod: it receives spans over OTLP (gRPC 4317) and
# answers queries over HTTP (3200). Traces are kept on an emptyDir: they are
# gone when the Pod goes.
apiVersion: v1
kind: Namespace
metadata:
  name: tracing
---
apiVersion: v1
kind: ConfigMap
metadata:
  name: tempo-config
  namespace: tracing
data:
  tempo.yaml: |
    server:
      http_listen_port: 3200
    distributor:
      receivers:
        otlp:
          protocols:
            grpc:
              endpoint: "0.0.0.0:4317"
    storage:
      trace:
        backend: local
        local:
          path: /var/tempo/traces
        wal:
          path: /var/tempo/wal
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: tempo
  namespace: tracing
spec:
  replicas: 1
  selector:
    matchLabels:
      app: tempo
  template:
    metadata:
      labels:
        app: tempo
    spec:
      containers:
        - name: tempo
          image: docker.io/grafana/tempo:2.7.2
          args: ["-config.file=/etc/tempo/tempo.yaml"]
          ports:
            - containerPort: 3200
              name: http
            - containerPort: 4317
              name: otlp-grpc
          readinessProbe:
            httpGet:
              path: /ready
              port: http
            periodSeconds: 5
          volumeMounts:
            - name: config
              mountPath: /etc/tempo
            - name: data
              mountPath: /var/tempo
          resources:
            requests:
              cpu: 20m
              memory: 128Mi
            limits:
              cpu: 500m
              memory: 512Mi
      volumes:
        - name: config
          configMap:
            name: tempo-config
        - name: data
          emptyDir: {}
---
apiVersion: v1
kind: Service
metadata:
  name: tempo
  namespace: tracing
spec:
  selector:
    app: tempo
  ports:
    - name: http
      port: 3200
      targetPort: http
    - name: otlp-grpc
      port: 4317
      targetPort: otlp-grpc
```

<!-- /tut -->

</details>

<details>
<summary>manifests/grafana.yaml</summary>

<!-- tut:include manifests/grafana.yaml -->

```yaml
# Grafana with Tempo as its only data source, to look at traces in a browser.
# Anonymous visitors are administrators: fine on a laptop, never elsewhere.
apiVersion: v1
kind: ConfigMap
metadata:
  name: grafana-datasources
  namespace: tracing
data:
  tempo.yaml: |
    apiVersion: 1
    datasources:
      - name: Tempo
        uid: tempo
        type: tempo
        access: proxy
        url: http://tempo.tracing.svc.cluster.local:3200
        isDefault: true
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: grafana
  namespace: tracing
spec:
  replicas: 1
  selector:
    matchLabels:
      app: grafana
  template:
    metadata:
      labels:
        app: grafana
    spec:
      containers:
        - name: grafana
          image: docker.io/grafana/grafana:12.3.0
          env:
            - name: GF_AUTH_ANONYMOUS_ENABLED
              value: "true"
            - name: GF_AUTH_ANONYMOUS_ORG_ROLE
              value: Admin
            - name: GF_AUTH_DISABLE_LOGIN_FORM
              value: "true"
          ports:
            - containerPort: 3000
              name: http
          readinessProbe:
            httpGet:
              path: /api/health
              port: http
            periodSeconds: 5
          volumeMounts:
            - name: datasources
              mountPath: /etc/grafana/provisioning/datasources
          resources:
            requests:
              cpu: 20m
              memory: 128Mi
            limits:
              cpu: 500m
              memory: 512Mi
      volumes:
        - name: datasources
          configMap:
            name: grafana-datasources
---
apiVersion: v1
kind: Service
metadata:
  name: grafana
  namespace: tracing
spec:
  type: NodePort
  selector:
    app: grafana
  ports:
    - name: http
      port: 3000
      targetPort: http
      nodePort: 30093
```

<!-- /tut -->

</details>

여기서 사용하는 Tempo 포트는 두 개입니다. **4317**번 포트는 OTLP(gRPC)로 span을 받습니다. Gateway, 스케줄러, vLLM에 이 포트의 주소를 설정합니다. **3200**번 포트는 HTTP 조회에 응답합니다. `/api/traces/<trace id>`는 trace 하나를 반환하고, `/api/search`는 trace를 검색합니다. Tempo에는 클러스터 외부에서 접속할 주소가 없으므로, 아래 단계에서는 `kubectl get --raw`에 Service 경로를 지정해 Kubernetes API 서버를 거쳐 3200번 포트에 접근합니다. 이 경로를 변수에 저장하고 Tempo가 준비됐는지, Grafana가 Tempo에 연결할 수 있는지 확인합니다.

```bash verify retry=12 delay=5
TEMPO=/api/v1/namespaces/tracing/services/tempo:3200/proxy
kubectl get --raw "$TEMPO/ready"; echo
kubectl get --raw "$TEMPO/ready" | grep '^ready$' >/dev/null
kubectl get --raw /api/v1/namespaces/tracing/services/grafana:3000/proxy/api/datasources/uid/tempo/health \
  | grep '"status":"OK"' >/dev/null
```

```text
ready
```

여기서는 Tempo가 `emptyDir`에 trace를 저장합니다. Pod가 사라지면 trace도 함께 사라집니다. 이 저장 방식은 튜토리얼 용도로만 적합합니다.

## 3단계: Gateway에 추적 설정 적용

Gateway의 Envoy 프록시는 span을 기록할 수 있지만 아직 추적 설정이 없습니다. Envoy Gateway에서는 **EnvoyProxy** 객체로 프록시를 설정합니다.

<!-- tut:include manifests/envoy-tracing.yaml -->

```yaml
# Settings for the Envoy proxy of one Gateway. It lives in the Gateway's
# namespace; the Gateway refers to it with spec.infrastructure.parametersRef.
apiVersion: gateway.envoyproxy.io/v1alpha1
kind: EnvoyProxy
metadata:
  name: tracing
  namespace: kserve
spec:
  telemetry:
    tracing:
      samplingRate: 100        # keep every request; far too many for production
      provider:
        type: OpenTelemetry
        backendRefs:
          - name: tempo
            namespace: tracing
            port: 4317
```

<!-- /tut -->

`provider`는 span을 보낼 위치를 지정합니다. 여기서는 `tracing` 네임스페이스에 있는 `tempo` Service의 4317번 포트입니다. `samplingRate: 100`을 지정하면 모든 요청을 기록합니다. 요청마다 trace를 남기면 메모리와 네트워크 자원을 사용하므로 운영 환경의 Gateway에서는 요청의 몇 퍼센트만 기록합니다. 여기서는 100으로 설정해 튜토리얼의 모든 요청에 trace를 남깁니다.

EnvoyProxy는 참조하는 리소스가 있어야 적용됩니다. Gateway는 `spec.infrastructure.parametersRef`로 같은 네임스페이스의 EnvoyProxy를 참조합니다. 설정은 해당 Gateway의 프록시에만 적용됩니다. 여기서 쓰는 Gateway는 `kserve` 네임스페이스의 `kserve-ingress-gateway`입니다. 클러스터의 모든 LLMInferenceService가 이 Gateway를 공유하므로 지금부터는 모두 추적 대상이 됩니다. 정리 단계에서 이 참조를 제거합니다. Envoy Gateway는 모든 Gateway의 프록시 Pod를 자체 네임스페이스인 `envoy-gateway-system`에서 실행하고, 각 Pod의 레이블에 Gateway 이름을 넣습니다. 이 Gateway의 프록시 Pod 이름과 각 컨테이너의 시작 시각을 기록해 둡니다.

```bash run
proxy_pod() {
  kubectl get pods -n envoy-gateway-system \
    -l gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway \
    -o jsonpath='{range .items[*]}{.metadata.name}{range .status.containerStatuses[*]} {.name} started {.state.running.startedAt}{end}{"\n"}{end}'
}
PROXY_POD=$(proxy_pod)
echo "proxy Pod: $PROXY_POD"
kubectl apply -f manifests/envoy-tracing.yaml
kubectl patch gateway kserve-ingress-gateway -n kserve --type merge -p '
{"spec":{"infrastructure":{"parametersRef":
  {"group":"gateway.envoyproxy.io","kind":"EnvoyProxy","name":"tracing"}}}}'
```

이후 단계에서 반복해서 쓸 함수를 정의합니다. `ask <trace id>`는 항상 같은 프롬프트로 토큰 20개를 요청하는 텍스트 완성 요청을 한 번 보내고, HTTP 상태 코드와 소요 시간을 초 단위로 출력합니다. `trace <trace id>`는 Tempo에서 trace를 JSON으로 가져옵니다. `scripts/trace-tree.py`는 그 JSON을 읽기 쉽게 출력만 하므로, 튜토리얼을 진행할 때 스크립트 내용을 읽을 필요는 없습니다.

```bash run
LLM_URL=$("$TUT_LIB/llmisvc/v1/gateway-url.sh" "$NS" demo-model)
TEMPO=/api/v1/namespaces/tracing/services/tempo:3200/proxy
new_trace_id() { python3 -c 'import secrets; print(secrets.token_hex(16))'; }
ask() {
  curl -s -o /dev/null -w 'HTTP %{http_code} in %{time_total} s\n' --max-time 120 \
    "${LLM_URL}/v1/completions" -H 'Content-Type: application/json' \
    ${1:+-H "traceparent: 00-$1-00000000000000aa-01"} \
    -d '{"model":"facebook/opt-125m","prompt":"Kubernetes is","max_tokens":20,"temperature":0}'
}
trace() { kubectl get --raw "$TEMPO/api/traces/$1"; }
# 이 네임스페이스의 HTTPRoute에서 스케줄러로 이어지는 경로 매칭 조건의 개수를 셉니다.
pool_matches() {
  kubectl get httproute -n "$NS" -o json | python3 -c '
import json, sys
n = 0
for route in json.load(sys.stdin)["items"]:
    for rule in route["spec"].get("rules", []):
        if any(b.get("kind") == "InferencePool" for b in rule.get("backendRefs", [])):
            n += len(rule.get("matches", [])) or 1
print(n)'
}
N=$(pool_matches); echo "route matches that lead to the scheduler: $N"
```

```text
route matches that lead to the scheduler: 16
```

마지막 함수는 서비스의 HTTPRoute에서 스케줄러로 이어지는 경로 매칭 조건을 셉니다. 여기서 나온 16이라는 수는 아래의 모든 trace에 다시 나타납니다. 이 단계에서 첫 trace를 출력한 뒤 그 이유를 살펴봅니다. (학습 경로에서는 이전 튜토리얼의 AIGatewayRoute가 네임스페이스에 남아 있고, 그 라우트에서 매칭 조건 하나가 추가되어 17개가 됩니다. 이 경우 여기부터 16은 17로, 18은 19로, 51은 54로 읽습니다. 검증 명령은 실제로 찾은 개수를 사용합니다.)

<details>
<summary>scripts/trace-tree.py</summary>

<!-- tut:include scripts/trace-tree.py -->

```python
#!/usr/bin/env python3
"""Print a trace from Tempo (JSON on stdin) as a tree: one line per span.

Usage: kubectl get --raw <tempo>/api/traces/<trace id> | python3 scripts/trace-tree.py [option]
  --count        print only how many spans each service sent, by span name
  --parents      print only which span each kind of span hangs under
  --attrs NAME   also print the attributes of the spans called NAME
  --depth N      leave out spans deeper than N levels
"""
import base64
import collections
import json
import sys

args = sys.argv[1:]
count_only = "--count" in args
attrs_of = args[args.index("--attrs") + 1] if "--attrs" in args else None
max_depth = int(args[args.index("--depth") + 1]) if "--depth" in args else 99

try:
    data = json.load(sys.stdin)
except ValueError:
    sys.exit("Tempo has no such trace (yet)")

spans = []
for batch in data.get("batches", []):
    service = "?"
    for attr in batch["resource"]["attributes"]:
        if attr["key"] == "service.name":
            service = attr["value"]["stringValue"]
    for scope in batch.get("scopeSpans", []):
        for span in scope["spans"]:
            span["service"] = service
            span["start"] = int(span["startTimeUnixNano"])
            span["ms"] = (int(span["endTimeUnixNano"]) - span["start"]) / 1e6
            # Envoy's names are long: keep what tells the spans apart.
            span["short"] = (span["name"].replace("async envoy.service.ext_proc.v3.", "")
                             .replace(" egress", "").split(" httproute/")[0])
            spans.append(span)

if not spans:
    sys.exit("no spans in this trace (yet)")

if count_only:
    counts = collections.Counter((s["service"], s["short"]) for s in spans)
    for (service, name), n in sorted(counts.items()):
        print(f"{n:3d}  {service:32s} {name}")
    print(f"{len(spans):3d}  spans in all")
    sys.exit(0)

spans.sort(key=lambda s: s["start"])
by_id = {s["spanId"]: s for s in spans}
t0 = spans[0]["start"]


def depth(span):
    d = 0
    while span.get("parentSpanId") in by_id:
        span = by_id[span["parentSpanId"]]
        d += 1
    return d


def span_id_hex(value):
    """Tempo prints span IDs in base64; traceparent has them in hex."""
    return base64.b64decode(value).hex()


if "--parents" in args:
    lines = collections.Counter()
    for s in spans:
        parent = by_id.get(s.get("parentSpanId"))
        if parent:
            above = f"{parent['short']} [{parent['service']}]"
        else:
            above = f"span {span_id_hex(s['parentSpanId'])}, not in this trace" if s.get("parentSpanId") else "nothing: it is the root"
        lines[f"{s['short']} [{s['service']}]  <-  {above}"] += 1
    for line, n in sorted(lines.items()):
        print(f"{n:3d}  {line}")
    sys.exit(0)

print(f"{'start':>9s} {'took':>10s}  span [service]")
for s in spans:
    if depth(s) > max_depth:
        continue
    print(f"{(s['start'] - t0) / 1e6:7.1f}ms {s['ms']:8.1f}ms  {'  ' * depth(s)}{s['short']} [{s['service']}]")
    if attrs_of and s["short"] == attrs_of:
        for attr in s.get("attributes", []):
            value = next(iter(attr["value"].values()))
            print(f"{'':22s}{attr['key']} = {value}")
```

<!-- /tut -->

</details>

`ask`가 보내는 헤더를 살펴봅니다. `traceparent`는 프로그램 사이에서 trace를 이어 가기 위한 표준 헤더(W3C Trace Context)입니다.

```text
traceparent: 00-<trace id, 32 hex digits>-<span id of the sender, 16 hex digits>-01
```

`00`은 형식 버전이고, 끝의 `01`은 이 trace를 기록 중이므로 받는 쪽에서도 자신이 처리한 구간을 기록하라는 뜻입니다. 헤더를 받은 프로그램은 자체 span에 같은 trace ID를 쓰고, 보낸 쪽의 span을 부모로 지정합니다. 여기서는 호출자인 `curl`이 span을 기록하지 않으므로 임의로 정한 `00000000000000aa`를 span ID로 씁니다. 호출자는 요청을 보내기 전부터 trace ID를 알기 때문에 나중에 Tempo에서 바로 그 trace를 조회할 수 있습니다.

마지막 두 자리는 기록 여부를 결정합니다. 같은 요청에서 이 값을 `00`(기록 안 함)으로 바꿔 보냈더니 HTTP 200 응답이 돌아왔습니다. Gateway를 100% 기록하도록 설정했지만 어느 프로그램도 이 요청의 span을 Tempo로 보내지 않았습니다. `samplingRate`는 기록 여부가 정해지지 않은 채 들어온 요청 중 프록시가 기록할 비율입니다. 호출자가 이미 정했다면 프록시는 그 결정을 따릅니다.

Envoy는 몇 초 안에 새 설정을 반영합니다. 아래 검증은 임시 trace ID로 요청을 보내고 Tempo에서 해당 trace를 조회하는 과정을 반복합니다. HTTP 200 응답이 돌아오고 스케줄러 호출 span 16개와 나머지 span 2개가 모두 모여 총 18개가 되면 검증을 마칩니다.

```bash verify retry=24 delay=5
probe=$(new_trace_id)
ask "$probe" | grep '^HTTP 200 '
sleep 8   # 프록시는 span을 모아서 보냅니다.
out=$(trace "$probe" | python3 scripts/trace-tree.py --count | tail -n 1); echo "$out"
[ "$out" = "$(printf '%3d' $((N + 2)))  spans in all" ]
```

이제 살펴볼 요청을 새 trace ID로 보내고, Tempo에 해당 ID로 저장된 span의 개수를 셉니다. 프록시가 몇 초마다 span을 모아 보내므로 검증을 재시도합니다.

```bash run
T1=$(new_trace_id); echo "trace id: $T1"
ask "$T1"
```

```text
trace id: 8ec9f59dc80e9f372d06a9c26e56e681
HTTP 200 in 0.835244 s
```

```bash verify retry=12 delay=5
out=$(trace "$T1" | python3 scripts/trace-tree.py --count); echo "$out"
echo "$out" | grep "^$(printf '%3d' $((N + 2)))  spans in all$" >/dev/null
```

```text
 16  kserve-ingress-gateway.kserve    ExternalProcessor.Process
  1  kserve-ingress-gateway.kserve    ingress
  1  kserve-ingress-gateway.kserve    router
 18  spans in all
```

trace ID와 소요 시간은 실행마다 다릅니다. (프록시가 아직 span을 모두 보내지 않았다면 첫 조회에서 더 적게 나올 수 있습니다.) trace의 span 18개를 모두 보낸 프로그램은 하나입니다. `kserve-ingress-gateway.kserve`는 프록시가 Gateway 이름과 네임스페이스를 조합해 붙인 자체 이름입니다. 프록시는 재시작 없이 설정을 반영했습니다.

```bash verify
echo "proxy Pod before: $PROXY_POD"
echo "proxy Pod now:    $(proxy_pod)"
[ "$(proxy_pod)" = "$PROXY_POD" ]
```

Pod가 그대로이고 컨테이너 두 개의 시작 시각도 이전과 같습니다. Pod와 그 안의 컨테이너 모두 교체되지 않았습니다. Envoy Gateway는 경로 설정을 전달할 때와 마찬가지로 리스너 설정에 추적 설정을 담아 실행 중인 프록시에 전달합니다.

trace를 트리로 출력합니다. span마다 한 줄에 첫 span의 시작을 기준으로 한 시작 시점과 소요 시간이 표시됩니다.

```bash run
trace "$T1" | python3 scripts/trace-tree.py
```

```text
    start       took  span [service]
    0.0ms    834.4ms  ingress [kserve-ingress-gateway.kserve]
    0.1ms    834.3ms    ExternalProcessor.Process [kserve-ingress-gateway.kserve]
    1.4ms    832.9ms    ExternalProcessor.Process [kserve-ingress-gateway.kserve]
    1.8ms    832.2ms    ExternalProcessor.Process [kserve-ingress-gateway.kserve]
    ... (12 more of the same, each starting 0.2 to 0.5 ms after the one before)
    5.6ms    825.7ms    ExternalProcessor.Process [kserve-ingress-gateway.kserve]
    6.0ms    825.1ms    router [kserve-ingress-gateway.kserve]
```

위 수치는 이 튜토리얼을 실행해 얻은 예시입니다. span은 세 종류입니다.

| span | 프록시가 한 일 |
|------|--------------------|
| `ingress` | 요청이 프록시에 도착한 순간부터 응답의 마지막 바이트를 보낼 때까지의 전체 구간입니다. 다른 span은 모두 이 아래에 있습니다. |
| `ExternalProcessor.Process` | 스케줄러(EPP)에 요청을 어느 Pod로 보낼지 한 번 묻는 구간입니다. 전체 이름은 `async envoy.service.ext_proc.v3.ExternalProcessor.Process egress`입니다. Envoy가 호출한 gRPC 메서드를 나타내며, 스크립트에서는 짧게 표시합니다. |
| `router` | 스케줄러가 고른 Pod로 요청을 보낸 뒤 응답이 돌아올 때까지의 구간입니다. 전체 이름은 요청과 일치한 경로 규칙인 `httproute/<namespace>/demo-model-kserve-route/rule/0`으로 끝납니다. |

**스케줄러를 16번 호출하는 이유**  
KServe가 이 서비스에 만든 HTTPRoute는 모든 요청에 적용되는 규칙 하나를 두는 대신, 클라이언트가 사용할 수 있는 경로를 나열합니다. `/v1/completions`, `/v1/chat/completions` 등의 경로가 각각 여러 접두사 아래에 있고, 이 중 경로 매칭 조건 16개가 요청을 스케줄러로 보냅니다. Envoy Gateway는 그 16개 조건마다 프록시에 스케줄러 필터를 하나씩 추가합니다. 요청이 어느 경로로 들어오든 필터 16개를 모두 거칩니다. 결국 필터 16개가 같은 요청을 놓고 스케줄러에 같은 질문을 한 번씩 합니다. ([LLMInferenceService 요청 흐름](../llmisvc-request-flow/)에 매칭 조건과 필터 목록이 있습니다.) 이 동작은 해당 라우트에서 프록시 설정을 생성하는 방식에서 비롯되며, 사용자가 지정한 설정과는 무관합니다. 설정을 열어보지 않아도 trace에서 span 16개가 차례로 나타나는 것을 확인할 수 있습니다. 이어서 이 호출에 걸린 시간을 살펴봅니다. 라우트의 매칭 조건 수와 trace의 스케줄러 호출 span 수가 같은지 확인합니다.

```bash verify
calls=$(trace "$T1" | python3 scripts/trace-tree.py --count | awk '$3 == "ExternalProcessor.Process" {print $1}')
echo "route matches that lead to the scheduler: $(pool_matches)"
echo "scheduler calls in the trace:             $calls"
[ "$calls" = "$(pool_matches)" ]
```

```text
route matches that lead to the scheduler: 16
scheduler calls in the trace:             16
```

**모든 호출 span이 요청만큼 오래 지속되는 이유**
스케줄러가 Pod 선택을 마치고 응답해도 호출 span은 끝나지 않습니다. 스케줄러가 돌아오는 응답도 살펴보기 때문에 Envoy는 요청 처리가 끝날 때까지 호출 스트림을 열어 둡니다. 따라서 span의 지속 시간만으로는 스케줄러가 처리에 쓴 시간을 알 수 없습니다. 대신 span의 *시작 시점*을 봅니다. Envoy는 스케줄러의 응답을 받을 때마다 다음 필터로 넘어가므로 각 span은 앞선 span보다 조금 늦게 시작합니다. 살펴본 모든 실행에서 첫 호출이 가장 오래 걸렸고, 이 예에서는 1.3 ms가 걸렸습니다. 스케줄러의 마지막 응답이 들어오면 `router` span이 시작합니다. 이 예에서는 요청이 들어온 지 6.0 ms 뒤였습니다. 이 시간이 Gateway 처리와 스케줄러 호출 16번에 걸린 전체 시간으로, 이 요청의 1% 미만입니다. 나머지 99%는 Pod가 처리에 쓴 시간으로 `router` span에 담깁니다.

`router` span에는 요청을 보낸 대상 Pod도 기록됩니다. span에는 속성이 있으므로 `router`의 속성을 출력해 확인합니다.

```bash run
trace "$T1" | python3 scripts/trace-tree.py --attrs router | grep -A 8 ' router '
```

```text
    6.0ms    825.1ms    router [kserve-ingress-gateway.kserve]
                      http.protocol = HTTP/1.1
                      upstream_address = 10.244.1.27:8000
                      peer.address = 10.244.1.27:8000
                      component = proxy
                      upstream_cluster = httproute/llmisvc-tracing/demo-model-kserve-route/rule/0
                      upstream_cluster.name = httproute/llmisvc-tracing/demo-model-kserve-route/rule/0
                      http.status_code = 200
                      response_flags = -
```

`upstream_address`는 요청이 전달된 주소입니다. 이 주소가 vLLM Pod의 주소인지 확인합니다.

```bash verify
pod_ip=$(kubectl get pods -n "$NS" -l app.kubernetes.io/component=llminferenceservice-workload \
  -o jsonpath='{.items[0].status.podIP}')
echo "vLLM Pod IP: $pod_ip"
trace "$T1" | python3 scripts/trace-tree.py --attrs router | grep "upstream_address = ${pod_ip}:8000" >/dev/null
```

지금까지의 trace는 요청이 Pod에 도착한 뒤 내부에서 무슨 일이 일어났는지 보여 주지 않습니다. vLLM이 사용한 약 0.8초는 세부 구간 없이 막대 하나로만 보입니다.

## 4단계: 스케줄러와 vLLM에도 추적 설정 적용

스케줄러와 vLLM도 span을 기록할 수 있습니다. LLMInferenceService에서 `spec.tracing` 필드 하나로 두 프로그램의 추적을 켭니다. 두 번째 매니페스트는 첫 번째 매니페스트에 이 필드를 추가한 것입니다.

```bash run
diff manifests/llmisvc-cpu.yaml manifests/llmisvc-cpu-tracing.yaml || true
```

```text
9a10,14
>   # The scheduler (EPP) and vLLM send their spans here (OTLP over gRPC).
>   tracing:
>     exporterEndpoint: "http://tempo.tracing.svc.cluster.local:4317"
>     # Keep every trace that nobody upstream decided about. KServe's default is 0.05.
>     samplerArg: "1"
```

이 필드에서 생략한 값은 기본값으로 채웁니다. KServe는 LLMInferenceService에 적용할 기본값을 `kserve` 네임스페이스의 LLMInferenceServiceConfig 객체에 보관하고, 각 LLMInferenceService에 빠진 값을 채웁니다. 추적 기본값을 담은 객체는 `kserve-config-llm-tracing`입니다. KServe 소스 코드에 따르면 `spec.tracing`이 있는 서비스에만 이 객체를 적용합니다. `tracing: {}`처럼 비워 두면 이 객체에서 네 값을 모두 가져옵니다.

```bash run
kubectl get llminferenceserviceconfig kserve-config-llm-tracing -n kserve \
  -o jsonpath='{.spec.tracing}{"\n"}'
```

```text
{"exporter":"otlp","exporterEndpoint":"http://otel-collector:4317","sampler":"parentbased_traceidratio","samplerArg":"0.05"}
```

기본값 중 두 개가 이 환경에 맞지 않아 매니페스트에서 값을 따로 지정합니다.

- `exporterEndpoint`의 기본 대상은 서비스와 같은 네임스페이스에 있는 `otel-collector`입니다. 여기에는 그 이름의 수집기가 없으므로 span을 Tempo로 보냅니다.
- `samplerArg`의 기본값은 `0.05`입니다. sampler인 `parentbased_traceidratio`는 보낸 쪽에서 기록 여부를 정했으면 그 결정을 따르고, 아무도 정하지 않았으면 지정된 비율만큼 trace를 기록합니다. 기록 여부가 정해지지 않은 요청은 0.05일 때 스케줄러가 20개 중 1개꼴로 trace를 시작하고, `"1"`일 때 모두 기록합니다. vLLM도 같은 sampler를 사용하지만, 요청의 기록 여부는 프록시가 항상 먼저 결정하므로 vLLM이 직접 결정할 일은 없습니다(5단계).

매니페스트를 적용해 기존 서비스를 갱신합니다.

```bash run
kubectl apply -f manifests/llmisvc-cpu-tracing.yaml -n "$NS"
```

KServe는 직접 추적하지 않습니다. 서비스의 Deployment 두 개를 갱신해 각 프로그램이 추적하도록 설정합니다. 두 Deployment에 새 설정이 반영될 때까지 기다린 뒤 내용을 확인합니다.

```bash verify retry=30 delay=5
show() { kubectl get deployment "$1" -n "$NS" -o jsonpath="$2"; }
show demo-model-kserve-router-scheduler '{.spec.template.spec.containers[0].args}' | grep -e '--tracing=true' >/dev/null
show demo-model-kserve '{.spec.template.spec.containers[0].args}' | grep -e '--otlp-traces-endpoint' >/dev/null
echo "scheduler args (last): $(show demo-model-kserve-router-scheduler '{.spec.template.spec.containers[0].args}' | sed 's/.*,//')"
show demo-model-kserve-router-scheduler '{range .spec.template.spec.containers[0].env[*]}{.name}={.value}{"\n"}{end}' | grep '^OTEL_.*=.' | grep -v RESOURCE
echo "vLLM args: $(show demo-model-kserve '{.spec.template.spec.containers[0].args}')"
show demo-model-kserve '{range .spec.template.spec.containers[0].env[*]}{.name}={.value}{"\n"}{end}' | grep '^OTEL_SERVICE_NAME'
```

```text
scheduler args (last): "--tracing=true"]
OTEL_SERVICE_NAME=inference-scheduler
OTEL_EXPORTER_OTLP_ENDPOINT=http://tempo.tracing.svc.cluster.local:4317
OTEL_TRACES_EXPORTER=otlp
OTEL_TRACES_SAMPLER=parentbased_traceidratio
OTEL_TRACES_SAMPLER_ARG=1
vLLM args: ["--otlp-traces-endpoint","http://tempo.tracing.svc.cluster.local:4317","--collect-detailed-traces","all"]
OTEL_SERVICE_NAME=inference-server-decode
```

- **스케줄러**에는 `--tracing=true` 플래그와 표준 OpenTelemetry 환경 변수가 전달됩니다. 환경 변수는 span을 보낼 주소(`OTEL_EXPORTER_OTLP_ENDPOINT`), 전송 방식(`otlp`), sampler를 지정합니다. 스케줄러의 span에는 `inference-scheduler`라는 이름이 붙습니다.
- **vLLM**에는 별도의 플래그 두 개가 전달됩니다. `--otlp-traces-endpoint`에는 같은 주소를 지정하고, `--collect-detailed-traces all`을 지정하면 모델 내부의 각 단계에 걸린 시간도 측정합니다(6단계). vLLM도 같은 환경 변수를 받으며, span에는 `inference-server-decode`라는 이름이 붙습니다.

두 이름은 KServe에서 정합니다. 두 컨테이너 모두 서비스의 네임스페이스와 이름을 담은 `OTEL_RESOURCE_ATTRIBUTES`도 받습니다. vLLM 이름의 `-decode`는 KServe가 이 Pod의 역할에 붙인 이름이며, 6단계에서 살펴볼 decode 시간을 뜻하지 않습니다. KServe 소스에는 `inference-server-prefill`이라는 이름도 있습니다. 프롬프트를 읽는 작업과 답변을 생성하는 작업을 두 종류의 Pod에 나눠 맡기는 서비스에서 쓰는 이름입니다. 이 예제 서비스에는 `inference-server-decode` 역할의 Pod만 있습니다.

Pod 템플릿이 바뀌면 새 Pod가 생성되며, 두 Deployment의 교체 방식은 서로 다릅니다. 스케줄러 Deployment는 `Recreate` 전략을 사용합니다. 기존 Pod를 중지한 다음에야 새 Pod를 시작합니다. 새 Pod가 응답할 때까지 동작하는 스케줄러가 없으므로 서비스는 `Ready` 상태가 아니며, 요청에는 모두 HTTP 500이 반환됩니다. 초당 요청 한 건을 보내 측정한 결과, 추적을 켤 때와 끌 때 모두 `kubectl apply` 실행 후 3초부터 47초까지 HTTP 500이 돌아왔습니다. vLLM Deployment는 롤링 업데이트를 사용합니다. 새 Pod가 모델 로딩을 마칠 때까지 기존 Pod가 응답하며, CPU에서는 모델 로딩에 1~2분이 걸립니다. 따라서 실행 중인 서비스에서 추적을 켜거나 끄면 서비스가 1분 가까이 중단됩니다.

```bash verify retry=6 delay=10
kubectl rollout status deployment/demo-model-kserve-router-scheduler -n "$NS" --timeout=300s
kubectl rollout status deployment/demo-model-kserve -n "$NS" --timeout=900s
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=300s
ask | grep '^HTTP 200 '
```

마지막 줄에서 trace ID 없이 요청을 보내고, HTTP 200이 돌아와야 검증을 통과합니다. 이렇게 하면 서비스 중단이 끝난 뒤에 다음 단계가 시작됩니다.

## 5단계: 요청 하나, trace 하나, span을 보내는 프로그램 세 개

새 trace ID로 3단계와 같은 요청을 보내고, 해당 ID로 Tempo에 저장된 span을 셉니다. 스케줄러와 vLLM도 span을 모아 보내므로 검증을 재시도합니다.

```bash run
T2=$(new_trace_id); echo "trace id: $T2"
ask "$T2"
```

```text
trace id: 9f6a7ac9cd690e25c1be59ba64547638
HTTP 200 in 0.925802 s
```

```bash verify retry=12 delay=5
out=$(trace "$T2" | python3 scripts/trace-tree.py --count); echo "$out"
echo "$out" | grep "^$(printf '%3d' $((3 * N + 3)))  spans in all$" >/dev/null
```

```text
 16  inference-scheduler              gateway.request
 16  inference-scheduler              gateway.request_orchestration
  1  inference-server-decode          llm_request
 16  kserve-ingress-gateway.kserve    ExternalProcessor.Process
  1  kserve-ingress-gateway.kserve    ingress
  1  kserve-ingress-gateway.kserve    router
 51  spans in all
```

앞서 본 것과 같은 프록시 span 18개에 새 span 33개가 추가됐습니다.

- `gateway.request` 16개는 스케줄러가 호출마다 하나씩 기록한 span입니다. Envoy 쪽 span과 마찬가지로 요청 처리가 끝날 때까지 열린 상태로 유지됩니다.
- `gateway.request_orchestration` 16개는 각 호출에서 스케줄러가 Pod를 고르는 구간입니다. 모델 이름을 읽고 Pod별로 점수를 매겨 하나를 고릅니다. 이 예에서 첫 결정에는 2.3 ms가 걸렸고, 나머지는 각각 0.2 ms 이내에 끝났습니다.
- `llm_request` 1개는 vLLM 내부에서 요청을 처리하는 구간입니다.

세 프로그램은 서로의 span 전송과 무관하게 각자 별도의 연결로 span을 Tempo에 보냈습니다. Tempo는 trace ID가 같은 span을 하나로 묶었습니다. 누가 누구에게 trace ID를 전달했을까요? 트리에서 span의 부모와 자식을 확인합니다.

```bash run
trace "$T2" | python3 scripts/trace-tree.py --parents
```

```text
 16  ExternalProcessor.Process [kserve-ingress-gateway.kserve]  <-  ingress [kserve-ingress-gateway.kserve]
 16  gateway.request [inference-scheduler]  <-  span 00000000000000aa, not in this trace
 16  gateway.request_orchestration [inference-scheduler]  <-  gateway.request [inference-scheduler]
  1  ingress [kserve-ingress-gateway.kserve]  <-  span 00000000000000aa, not in this trace
  1  llm_request [inference-server-decode]  <-  router [kserve-ingress-gateway.kserve]
  1  router [kserve-ingress-gateway.kserve]  <-  ingress [kserve-ingress-gateway.kserve]
```

각 줄은 `자식 span <- 부모 span` 순서로 읽습니다.

- `ingress`의 부모는 `00000000000000aa`이며, 출력에는 `not in this trace`라고 표시됩니다. 호출자가 임의로 정한 span ID로, `curl`은 `traceparent`에 이 ID를 넣었지만 해당 ID의 span을 Tempo에 보내지는 않았습니다.
- `llm_request`의 부모는 `router`입니다. Envoy는 Pod로 요청을 보낼 때 `traceparent`를 자신이 만든 값으로 바꿉니다. trace ID는 그대로 두고 발신 span을 `router`로 지정합니다. vLLM은 이 헤더를 읽고 그 지점부터 trace를 이어갑니다.
- `gateway.request`와 `ExternalProcessor.Process`는 같은 호출의 양쪽을 기록하지만 두 span 사이에 **부모·자식 관계는 없습니다**. `gateway.request`의 부모는 `ingress`와 마찬가지로 호출자의 span입니다. Envoy는 스케줄러를 호출할 때마다 요청의 HTTP 헤더를 넘깁니다. 스케줄러 소스 코드에 따르면 그중 `traceparent`에서 부모 span을 정하며, 위 출력도 이와 일치합니다. 그때까지 헤더는 호출자가 보낸 값 그대로입니다. Envoy는 Pod로 요청을 보낼 때에만 자체 `traceparent`를 씁니다. 따라서 trace에는 어느 `gateway.request`가 어느 `ExternalProcessor.Process`와 짝을 이루는지 나타나지 않습니다. 각 쌍이 차례로 시작되는 시점이 유일한 단서입니다.

```bash verify
p=$(trace "$T2" | python3 scripts/trace-tree.py --parents)
echo "$p" | grep '^  1  llm_request \[inference-server-decode\]  <-  router ' >/dev/null
echo "$p" | grep "^$(printf '%3d' "$N")  gateway.request \[inference-scheduler\]  <-  span 00000000000000aa, not in this trace$" >/dev/null
echo "$p" | grep '^  1  ingress \[kserve-ingress-gateway.kserve\]  <-  span 00000000000000aa, not in this trace$' >/dev/null
```

스케줄러의 span이 이 trace에 포함된 것은 호출자가 trace ID를 보냈기 때문입니다. 7단계에서는 호출자가 ID를 보내지 않으면 어떻게 되는지 확인합니다.

## 6단계: 시간이 걸린 구간 확인

새 trace의 전체 트리를 출력합니다.

```bash run
trace "$T2" | python3 scripts/trace-tree.py
```

```text
    start       took  span [service]
    0.0ms    925.2ms  ingress [kserve-ingress-gateway.kserve]
    0.1ms    925.1ms    ExternalProcessor.Process [kserve-ingress-gateway.kserve]
    6.4ms    919.0ms  gateway.request [inference-scheduler]
    6.5ms      2.3ms    gateway.request_orchestration [inference-scheduler]
    9.3ms    915.7ms    ExternalProcessor.Process [kserve-ingress-gateway.kserve]
    9.6ms    915.5ms  gateway.request [inference-scheduler]
    9.6ms      0.1ms    gateway.request_orchestration [inference-scheduler]
    9.9ms    914.8ms    ExternalProcessor.Process [kserve-ingress-gateway.kserve]
   10.2ms    914.7ms  gateway.request [inference-scheduler]
   10.2ms      0.1ms    gateway.request_orchestration [inference-scheduler]
    ... (13 more groups of these three lines)
   14.4ms    906.4ms    router [kserve-ingress-gateway.kserve]
   15.9ms    904.0ms      llm_request [inference-server-decode]
```

들여쓰기 없이 표시된 줄은 이 trace 안에 부모가 없는 span입니다. `ingress`와 `gateway.request` span 16개는 모두 호출자 span의 자식입니다(5단계).

이번 요청에는 925 ms, 3단계 요청에는 835 ms가 걸렸습니다. 이 차이를 추적에 드는 비용으로 볼 수는 없습니다. 이 컴퓨터에서 같은 요청을 여러 번 실행했을 때 Pod의 추적을 켜든 끄든 실행마다 0.83~0.93초가 걸렸습니다. 추적이 켜져 있던 7단계의 요청은 0.84초가 걸렸습니다.

출력의 위에서부터 시작 시점을 따라가 봅니다. 첫 호출이 가장 오래 걸렸습니다. 프록시는 0.1 ms에 호출을 시작했고, 스케줄러는 6.4 ms에 호출을 받아 Pod를 고르는 데 2.3 ms를 썼습니다. 프록시는 9.3 ms에 다음 호출을 시작했습니다. 이 요청은 막 시작한 스케줄러 Pod의 첫 요청이었습니다. 두 번째 호출부터는 한 번에 약 0.3 ms가 걸렸습니다. 결정 자체에 0.2 ms 이하가 들었고 나머지는 왕복에 걸린 시간입니다. 16번의 호출이 끝난 14.4 ms 시점에 요청이 Pod로 출발했고, vLLM은 15.9 ms에 요청을 받았습니다. (여기서는 세 프로그램이 한 컴퓨터에서 실행되므로 시계가 일치합니다. 서로 다른 컴퓨터에서는 시계가 몇 밀리초 어긋나 자식 span이 부모보다 먼저 시작한 것처럼 보일 수 있습니다.)

이제 vLLM 내부에서 보낸 904 ms가 남습니다. `llm_request` span의 속성을 보면 이 시간이 어느 구간에 쓰였는지 알 수 있습니다.

```bash run
trace "$T2" | python3 scripts/trace-tree.py --attrs llm_request | grep -A 12 ' llm_request '
```

```text
   15.9ms    904.0ms      llm_request [inference-server-decode]
                      gen_ai.latency.time_to_first_token = 0.028437376022338867
                      gen_ai.latency.e2e = 0.9036691188812256
                      gen_ai.latency.time_in_queue = 0.00026982498820871115
                      gen_ai.usage.prompt_tokens = 6
                      gen_ai.usage.completion_tokens = 20
                      gen_ai.latency.time_in_model_prefill = 0.015935521048959345
                      gen_ai.latency.time_in_model_decode = 0.8754433419671841
                      gen_ai.latency.time_in_model_inference = 0.8913788630161434
                      gen_ai.request.id = cmpl-c1d52492-8b58-9cd8-88ee-dc3a1ec09551-0
                      gen_ai.request.top_p = 1
                      gen_ai.request.max_tokens = 20
                      gen_ai.request.n = 1
```

출력에 표시된 시간은 초 단위입니다. 그중 세 값은 차례로 진행되는 구간을 나타냅니다. 요청이 대기한 뒤 모델이 프롬프트를 읽고 답변을 생성합니다.

| 속성 | 의미 | 이 예의 측정값 |
|-----------|---------|---------|
| `time_in_queue` | vLLM 내부에서 엔진이 요청을 가져갈 때까지 기다린 시간 | 0.3 ms |
| `time_in_model_prefill` | 모델이 프롬프트 토큰 6개를 읽는 데 걸린 시간 | 16 ms |
| `time_in_model_decode` | 모델이 답변을 토큰 하나씩 생성하는 데 걸린 시간 | 875 ms |

나머지 세 값은 위 구간을 합하거나 일부 구간과 겹칩니다.

| 속성 | 의미 | 이 예의 측정값 |
|-----------|---------|---------|
| `time_in_model_inference` | prefill과 decode에 걸린 시간을 합한 값 | 891 ms |
| `e2e` | vLLM이 요청을 받은 순간부터 마지막 토큰까지의 전체 처리 시간 | 904 ms |
| `time_to_first_token` | 요청이 도착한 순간부터 응답의 첫 토큰까지 걸린 시간 | 28 ms |

`e2e`는 모델 내부에서 걸린 시간보다 12 ms 깁니다. 이 차이는 vLLM이 모델 연산 외에 HTTP 요청을 읽고, 프롬프트를 토큰으로 변환하고, 응답을 보내는 데 쓴 시간입니다. 이 중 대부분은 첫 토큰이 나오기 전에 걸렸습니다. 첫 토큰까지 걸린 28 ms 중 대기열과 prefill이 차지한 시간은 16 ms입니다.

이 요청에 대한 핵심 질문의 답은 다음과 같습니다.

```text
total (ingress)                          925 ms
Gateway and 16 scheduler calls            14 ms     2%   router starts at 14.4 ms
between the proxy and vLLM                 2 ms          router 906.4, llm_request 904.0
vLLM: queue                              0.3 ms
vLLM: reading the prompt                  16 ms     2%
vLLM: writing 20 tokens                  875 ms    95%
vLLM: outside the model                   12 ms     1%   e2e 903.7 less inference 891.4
proxy: after the Pod had answered          4 ms          router ends 920.8, ingress 925.2
```

Gateway, 스케줄러, 대기열은 이 요청에서 지연의 원인이 아니었습니다. 대부분의 시간은 토큰 생성에 쓰였습니다. 이 CPU에서는 토큰 하나를 생성하는 데 약 44 ms가 걸렸습니다. 이번 실행에서는 대기열이 쌓이지 않아 대기열 지연이 드러나지 않지만, 대기가 생기면 `time_in_queue`에서 확인할 수 있습니다. Pod가 다른 요청을 처리하느라 요청이 대기하면 `time_in_queue`가 `e2e`의 큰 비중을 차지하며, 복제본을 늘리면 도움이 됩니다. 이 요청처럼 대부분의 시간이 decode에 걸리면 복제본을 늘려도 도움이 되지 않습니다. `max_tokens`를 줄이거나 더 빠른 하드웨어를 쓰면 시간이 줄어듭니다.

이 속성들은 `--collect-detailed-traces all`을 지정했기 때문에 기록됩니다. 시간을 구간별로 보여 주는 두 속성이 있는지, 생성된 토큰 개수가 요청과 일치하는지 확인합니다.

```bash verify
a=$(trace "$T2" | python3 scripts/trace-tree.py --attrs llm_request)
echo "$a" | grep 'gen_ai.latency.time_in_queue = ' >/dev/null
echo "$a" | grep 'gen_ai.latency.time_in_model_decode = ' >/dev/null
echo "$a" | grep 'gen_ai.usage.completion_tokens = 20$' >/dev/null
```

## 7단계: 호출자가 trace ID를 보내지 않는 경우

대부분의 호출자는 `traceparent`를 보내지 않습니다. trace ID 없이 `ask`를 호출하면 이 헤더를 빼고 요청을 보냅니다. 조회할 ID가 없으므로 이 시점 이후에 시작된 trace를 Tempo에서 검색합니다. `found`는 각 trace의 ID와 첫 span을 보낸 프로그램 및 그 span의 이름을 출력합니다.

```bash run
SINCE=$(date +%s)
found() {
  kubectl get --raw "$TEMPO/api/search?start=${SINCE}&end=$(( $(date +%s) + 60 ))&limit=20" \
    | python3 -c '
import json, sys
for t in json.load(sys.stdin)["traces"]:
    print(t["traceID"], t.get("rootServiceName"), t.get("rootTraceName"))'
}
ask
```

Tempo의 검색 결과에 새 trace가 나타나기까지 몇 초가 걸립니다. 따라서 처음 몇 번의 검증에서는 아무것도 출력되지 않을 수 있습니다.

```bash verify retry=12 delay=5
out=$(found); echo "$out"
echo "$out" | grep ' kserve-ingress-gateway.kserve ingress$' >/dev/null
echo "$out" | grep ' inference-scheduler gateway.request$' >/dev/null
```

```text
92ab1da973fa0e8a1954932cbfcee472 inference-scheduler gateway.request
840692789a4aee956ea76e1b6401ce1b kserve-ingress-gateway.kserve ingress
```

요청 하나에 **trace 두 개**가 생겼습니다. 하나는 스케줄러에서, 다른 하나는 프록시에서 시작합니다. 두 ID를 저장하고 각각 조회합니다. 프록시 trace에서는 어떤 span이 있는지, 스케줄러 trace에서는 span의 부모와 자식이 어떻게 연결되는지 확인합니다.

```bash run
GW_TRACE=$(found | awk '$2 == "kserve-ingress-gateway.kserve" && $3 == "ingress" {print $1}' | tail -n 1)
EPP_TRACE=$(found | awk '$2 == "inference-scheduler" && $3 == "gateway.request" {print $1}' | tail -n 1)
echo "proxy's trace:     $GW_TRACE"
echo "scheduler's trace: $EPP_TRACE"
```

```bash verify retry=6 delay=5
g=$(trace "$GW_TRACE" | python3 scripts/trace-tree.py --count); echo "$g"; echo
e=$(trace "$EPP_TRACE" | python3 scripts/trace-tree.py --parents); echo "$e"
echo "$g" | grep "^$(printf '%3d' $((N + 3)))  spans in all$" >/dev/null
echo "$g" | grep '^  1  inference-server-decode  *llm_request$' >/dev/null
echo "$e" | grep '^  1  gateway.request \[inference-scheduler\]  <-  nothing: it is the root$' >/dev/null
echo "$e" | grep "^$(printf '%3d' $((N - 1)))  gateway.request \[inference-scheduler\]  <-  gateway.request \[inference-scheduler\]$" >/dev/null
```

```text
  1  inference-server-decode          llm_request
 16  kserve-ingress-gateway.kserve    ExternalProcessor.Process
  1  kserve-ingress-gateway.kserve    ingress
  1  kserve-ingress-gateway.kserve    router
 19  spans in all

 15  gateway.request [inference-scheduler]  <-  gateway.request [inference-scheduler]
  1  gateway.request [inference-scheduler]  <-  nothing: it is the root
 16  gateway.request_orchestration [inference-scheduler]  <-  gateway.request [inference-scheduler]
```

- **프록시**는 trace ID를 받지 못해 직접 만들었습니다. 프록시의 trace에는 자체 span 18개와 `llm_request`가 있습니다.
- **스케줄러**는 16번의 호출 중 첫 번째 호출에서 요청 헤더에 `traceparent`가 없음을 확인하고 자체 trace를 시작했습니다. 이때 `samplerArg`가 기록 여부를 결정합니다. KServe 기본값인 0.05를 쓰면 요청 20개 중 1개꼴로 trace를 시작합니다. 스케줄러는 이 trace의 `traceparent`를 요청 헤더에도 넣었습니다. 이후 15번의 호출은 이 헤더를 읽고, 각 호출의 span은 첫 호출 span의 자식이 됐습니다.
- 요청에 스케줄러의 `traceparent`가 들어 있었지만 **vLLM**의 span은 프록시의 trace에만 포함됩니다. 5단계에서처럼 프록시가 Pod로 요청을 보낼 때 헤더를 자신이 만든 값으로 바꾸기 때문입니다.

두 trace 모두 실제 처리 과정을 기록하지만 어느 쪽도 전체 흐름을 보여 주지 않습니다. 프록시의 trace에는 스케줄러의 기록이 빠져 있고, 스케줄러의 trace에는 자체 기록만 있습니다. 두 trace를 서로 연결하는 정보는 없습니다. 이 설정에서는 스케줄러가 프록시의 trace를 이어받게 할 방법을 찾지 못했습니다. 따라서 요청 경로에서 span을 기록할 수 있는 프로그램 중 가장 앞에 있는 프로그램이 trace를 시작해야 합니다. 모델을 호출하는 애플리케이션이 `traceparent`를 보내면 5단계와 같이 하나의 trace가 만들어지고, 애플리케이션의 span이 그 맨 위에 놓입니다.

## 8단계: 요청 없이 생성되는 trace

vLLM은 자체 시작 과정도 추적합니다. span 이름 `Overall Loading`으로 검색합니다. Tempo의 검색 언어인 TraceQL에서는 조건을 중괄호로 감쌉니다. 쿼리를 경로에 넣어 보내려면 URL 인코딩이 필요합니다.

```bash verify retry=12 delay=5
q=$(python3 -c 'import urllib.parse; print(urllib.parse.quote("{ name = \"Overall Loading\" }"))')
load_trace=$(kubectl get --raw "$TEMPO/api/search?q=${q}&limit=20" \
  | python3 -c 'import json, sys; t = json.load(sys.stdin)["traces"]; print(max(t, key=lambda x: int(x["startTimeUnixNano"]))["traceID"] if t else "")')
[ -n "$load_trace" ]
trace "$load_trace" | python3 scripts/trace-tree.py --depth 3
```

```text
    start       took  span [service]
    0.0ms  45297.5ms  Overall Loading [inference-server-decode]
    0.1ms  45297.4ms    AsyncMPClient init [inference-server-decode]
10569.2ms  34727.7ms      EngineCoreProc init [inference-server-decode]
10579.1ms    728.0ms        Executor init [inference-server-decode]
11307.2ms  33498.7ms        Prepare model [inference-server-decode]
```

4단계에서 시작한 Pod의 trace입니다. 모델을 이미 내려받았는데도 vLLM Pod가 준비되기까지 1분 가까이 걸리는 이유를 볼 수 있습니다. 이 예에서는 전체 45초 중 10.6초가 지난 뒤에야 엔진 프로세스가 작업을 시작했습니다. `EngineCoreProc init`의 시작 시점에서 이 시간을 확인할 수 있습니다. 이 작은 모델의 가중치를 불러오는 작업이 포함된 `Executor init`에는 0.7초가 걸렸습니다. vLLM이 요청을 받기 전 마지막 단계인 `Prepare model`에는 33.5초가 걸렸습니다. Pod가 늦게 시작하면 이 trace를 먼저 확인합니다. trace에는 각 단계의 이름이 나오지만 단계 내부에서 무슨 일이 일어나는지까지는 나오지 않습니다. `--depth 3`으로 가려지는 것은 더 깊은 단계의 짧은 span 몇 개뿐입니다. 예를 들어 `Prepare model` 아래에 있는 KV 캐시 span은 0.2초입니다. 그래서 여기서도 33.5초는 막대 하나로 표시됩니다. 이 trace에도 `samplerArg`가 적용되는지는 검증하지 않았습니다.

## 9단계: Grafana에서 trace 보기

지금까지는 `kubectl`로 Tempo에서 trace를 조회했습니다. trace는 시간축에 span마다 막대를 하나씩 그리면 한눈에 파악하기 쉽습니다. Grafana가 이렇게 표시해 줍니다. 2단계에서 Tempo를 데이터 소스로 쓰는 Grafana를 설치해 클러스터 노드의 NodePort 30093으로 노출했습니다. Grafana에서 5단계의 trace를 열 주소를 출력합니다.

```bash run
GRAFANA_URL="http://$(echo "$LLM_URL" | sed 's|^http://\([^:/]*\).*|\1|'):30093"
echo "open: ${GRAFANA_URL}/explore?left=%7B%22datasource%22:%22tempo%22,%22queries%22:%5B%7B%22query%22:%22${T2}%22,%22queryType%22:%22traceql%22%7D%5D%7D"
```

출력된 주소를 브라우저에서 엽니다. **Explore** 화면이 열리며 데이터 소스로 **Tempo**가 선택되고 5단계의 trace ID가 쿼리로 설정됩니다. (직접 조회하려면 **Explore**에서 쿼리 유형으로 **TraceQL**을 고르고, trace ID를 붙여 넣은 뒤 **Run query**를 누릅니다.) 로그인은 필요 없습니다. 이 Grafana는 접속하는 누구에게나 관리자 권한을 주므로 노트북에서만 사용할 만한 설정입니다.

<a href="images/grafana-trace.png" target="_blank"><img src="images/grafana-trace.png" width="720" alt="Grafana에서 5단계의 trace를 연 화면입니다. 상단에는 kserve-ingress-gateway.kserve: ingress, trace ID, 소요 시간 925.38 ms, Services 3, 51 spans가 표시됩니다. 그 아래에는 span마다 한 줄이 있고, 시간축을 따라 막대가 표시됩니다. 맨 위에 ingress가 있고, 다음으로 async envoy.service.ext_proc.v3.ExternalProcessor.Process span 16개의 주황색 막대가 모두 오른쪽 끝까지 이어집니다. 이어서 router가 있고, 그 아래에 inference-server-decode의 llm_request가 짙은 색 막대로 표시됩니다. 그다음 보라색 inference-scheduler 구간에서는 긴 gateway.request 막대 아래마다 눈에 보이지 않을 만큼 짧은 gateway.request_orchestration 막대와 마이크로초 단위의 소요 시간이 표시됩니다."></a>

화면을 위에서부터 살펴봅니다.

- 상단에는 첫 span을 보낸 프로그램과 span 이름, trace ID, 소요 시간(그림에서는 925.38 ms), 프로그램 세 개가 보냈다는 뜻의 `Services 3`, 그리고 `51 spans`가 표시됩니다.
- span마다 한 줄씩 표시합니다. 프로그램이 바뀌는 첫 줄에 해당 프로그램 이름이 굵게 표시됩니다. 막대는 span의 시작 시점과 지속 시간을 나타내며, 색은 프로그램마다 다릅니다. Grafana는 시간순으로 정렬하지 않고 부모 span을 기준으로 행을 배치합니다. 먼저 `ingress`와 그 아래의 모든 span이 나오고, 이어 호출자의 span 아래에 있는 스케줄러 span이 나옵니다(5단계).
- 스케줄러 호출 16번은 오른쪽 끝이 모두 같은 위치에 있는 주황색 막대 묶음입니다. 이유는 3단계에서 살펴봤습니다. 막대의 왼쪽 끝은 몇 픽셀 간격으로 어긋나 있으며, 이 시작 시점들이 14 ms에 걸쳐 있습니다.
- 마지막 주황색 줄은 `router`이고, 그 아래 짙은 색 막대가 `llm_request`입니다. `llm_request` 줄을 클릭하고 **Span attributes**를 열면 6단계에서 본 `gen_ai.latency.*` 값을 확인할 수 있습니다.
- 아래쪽 보라색 구간은 스케줄러입니다. 호출마다 긴 `gateway.request` 막대가 있고, 그 아래에는 막대를 그리기에는 너무 짧은 `gateway.request_orchestration`이 소요 시간과 함께 표시됩니다. 그림에 나온 첫 결정은 2.3 ms, 이후 결정은 30~110마이크로초가 걸렸습니다.

페이지를 열면 Grafana가 Tempo에서 trace를 가져옵니다. 아래 검증은 페이지와 같은 방식으로 Grafana의 데이터 소스를 거쳐 같은 trace를 요청하고 span 수를 셉니다.

```bash verify retry=6 delay=5
out=$(curl -s "${GRAFANA_URL}/api/datasources/proxy/uid/tempo/api/traces/${T2}" \
  | python3 scripts/trace-tree.py --count | tail -n 1); echo "$out"
[ "$out" = "$(printf '%3d' $((3 * N + 3)))  spans in all" ]
```

```text
 51  spans in all
```

## 정리

먼저 공유 Gateway에서 EnvoyProxy 참조를 제거해 Tempo를 삭제하기 전에 프록시가 추적을 멈추도록 합니다. 그런 다음 EnvoyProxy, 서비스와 해당 네임스페이스, Tempo와 Grafana가 있는 `tracing` 네임스페이스를 삭제합니다. 참조를 제거할 때도 프록시는 재시작하지 않습니다.

```bash cleanup
kubectl patch gateway kserve-ingress-gateway -n kserve --type merge \
  -p '{"spec":{"infrastructure":{"parametersRef":null}}}'
kubectl delete -f manifests/envoy-tracing.yaml --ignore-not-found
kubectl delete llminferenceservice demo-model -n "$NS" --ignore-not-found --wait=true
kubectl delete namespace "$NS" --ignore-not-found
kubectl delete -f manifests/grafana.yaml -f manifests/tempo.yaml --ignore-not-found
```

이 환경의 튜토리얼은 Kind 클러스터를 공유합니다. 클러스터 사용을 마쳤다면 환경의 `teardown.sh`로 삭제합니다.

## 배운 내용

- trace는 한곳에서 수집한 기록으로 만들어지지 않습니다. 프록시, 스케줄러, vLLM이 각각 자체 span을 기록해 Tempo로 보냅니다. `traceparent` 헤더의 공통 trace ID가 이 span을 하나의 trace로 묶습니다.
- Gateway의 `spec.infrastructure.parametersRef`로 `telemetry.tracing`이 설정된 EnvoyProxy 객체를 연결하면 추적이 시작됩니다. 실행 중인 프록시는 재시작 없이 설정을 반영합니다. 여기서 프록시가 보낸 span은 `ingress` 1개, `router` 1개, 스케줄러 호출 16개로 총 18개입니다.
- 호출 스트림을 계속 열어 두기 때문에 스케줄러 호출 span 16개는 요청이 끝날 때까지 지속됩니다. 프록시 처리와 스케줄러 호출에 든 전체 시간은 요청이 들어온 뒤 `router`가 시작하기까지입니다. 이 예에서 호출 16번을 포함해 6 ms가 걸렸고, 스케줄러가 재시작한 직후에는 14 ms가 걸렸습니다.
- `spec.tracing`을 지정하면 KServe가 스케줄러에 `--tracing=true`를, vLLM에 `--otlp-traces-endpoint`와 `--collect-detailed-traces all`을 전달합니다. 두 프로그램 모두 `OTEL_*` 환경 변수를 받고 새 Pod에서 실행됩니다. 기본 전송 주소와 기본 샘플링 비율 0.05는 `kserve-config-llm-tracing`에서 가져옵니다.
- vLLM은 프록시의 trace를 이어갑니다. 스케줄러가 이어받는 것은 호출자가 시작한 trace뿐입니다. 호출자가 `traceparent`를 보내지 않으면 요청 하나에 trace 두 개가 생깁니다.
- vLLM은 시작 과정도 `Overall Loading`으로 기록합니다. 이 예에서 전체 45초 중 33.5초가 걸린 구간은 가중치를 불러오는 작업이 아니라 `Prepare model` 단계였습니다.
- 전체 925 ms 중 2%는 Gateway와 스케줄러 처리에, 95%는 vLLM이 토큰 20개를 생성하는 데 쓰였습니다. `llm_request`의 속성은 vLLM 내부에서 대기열, 프롬프트 처리, 답변 생성에 걸린 시간을 각각 보여 줍니다. 이 시간으로 복제본을 늘리면 도움이 될지, 모델 자체가 느린지 구분할 수 있습니다.
