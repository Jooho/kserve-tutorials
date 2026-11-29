<!-- tut-translation source=README.md sha=6308ecca4435 -->
# 부하에 맞춰 확장하기 - WVA와 KEDA로 자동 확장

<!-- tut:header -->

<!-- tutorial.yaml에서 `./tut sync`로 생성됨 — 직접 수정하지 마세요. -->
> **상태:** 🚧 작성 중 · **검증된 KServe:** v0.20.0 · **환경:** [`kind-kserve/v1`](../../envs/kind-kserve/v1/) · **GPU:** 불필요
>
> 🌐 [English](README.md)

<!-- /tut -->

LLMInferenceService에 `replicas: 1`을 설정하면 부하와 관계없이 vLLM Pod를 1개로 유지합니다.
이 설정을 `scaling`으로 바꾸면 세 구성 요소가 실행할 Pod 수를 결정합니다.
**WVA**(Workload Variant Autoscaler)는 vLLM 지표를 읽어 필요한 복제본 수를 계산합니다.
**KEDA**는 그 값을 HorizontalPodAutoscaler(**HPA**)에 전달하고, HPA는 Deployment의 복제본 수를 변경합니다.
이 튜토리얼에서는 세 구성 요소를 설치하고 LLMInferenceService를 `scaling`으로 전환합니다.
그런 다음 요청을 보내 부하를 주고, 모델 서버의 지표가 새 Pod 추가로 이어졌다가 다시 원래 Pod 수로 돌아가는 과정을 살펴봅니다.

왜 세 구성 요소가 필요할까요? Kubernetes는 HPA로 Deployment의 복제본 수를 최솟값과 최댓값 사이에서 조정합니다.
HPA가 자체적으로 처리할 수 있는 지표는 CPU와 메모리뿐입니다. 그 밖의 값은 지표 API로 제공해야 합니다.
KEDA는 이 API를 제공하며, Prometheus에서 값을 가져와 자신이 만든 HPA로 전달합니다.
KEDA와 HPA는 모델 서버가 언제 포화 상태에 이르는지 판단할 수 없습니다.
WVA는 vLLM 지표를 읽어 원하는 복제본 수를 계산하고, 실제 확장은 이 역할을 이미 수행하는 KEDA와 HPA에 맡깁니다.
WVA 이름의 *variant*(변형)은 모델을 서빙하는 구성 한 가지를 뜻합니다. 여기서는 Deployment `demo-model-kserve` 하나가 해당합니다.
WVA는 같은 모델을 서빙하는 여러 변형의 비용을 비교할 수 있습니다. 예를 들어 서로 다른 두 종류의 GPU를 비교할 수 있지만, 이 튜토리얼에서는 변형을 하나만 사용합니다.

> **핵심 질문.** LLMInferenceService는 부하에 어떻게 자동으로 대응하며,
> Pod를 추가하고 제거하는 시점은 무엇이 결정합니까?

이 튜토리얼에서 살펴볼 내용입니다.

- `spec.scaling`을 설정하면 컨트롤러가 어떤 리소스를 만드는지 살펴봅니다.
  `spec.scaling`은 `replicas`를 대체하며, 두 필드를 동시에 설정할 수 없습니다.
- 각 구성 요소의 역할을 살펴봅니다. WVA는 각 Pod의 KV 캐시와 대기열을 바탕으로 복제본 수를 결정하고
  `wva_desired_replicas` 지표로 공개합니다. KEDA와 HPA는 이 지표에 따라 동작합니다.
  Prometheus는 이들 사이에서 지표를 전달합니다.
- WVA가 Pod의 포화를 판단하는 기준과, CPU에서 실행하는 이 작은 모델이 기본 임계값으로는 확장되지 않는 이유를 살펴봅니다.
- Pod는 1분 안에 추가되지만 부하가 끝나고 몇 분이 지나야 제거됩니다. 각각의 시점을 어떤 구성 요소가 정하는지 살펴봅니다.

<a href="images/autoscaling-overview.svg" target="_blank"><img src="images/autoscaling-overview.svg" width="720" alt="컨트롤러가 spec.scaling을 바탕으로 VariantAutoscaling과 ScaledObject를 만듭니다. Prometheus는 vLLM Pod에서 지표를 수집합니다. WVA는 HTTPS 프록시로 이 지표를 읽고 wva_desired_replicas를 공개합니다. KEDA가 이 지표를 읽어 HPA에 전달하면 HPA가 Deployment의 복제본 수를 설정합니다."></a>

그림을 클릭하면 원래 크기로 열립니다. 1부터 6까지의 숫자는 부하 변화가 전달되는 순서이며,
각 화살표는 지표 값이 이동하는 방향을 나타냅니다. Prometheus는 WVA나 KEDA를 호출하지 않습니다. WVA와 KEDA가 Prometheus를 조회하면 응답이 화살표 방향으로 이동합니다.
아래 단계에서 이 흐름을 차례로 구성합니다. 2~4단계에서는 그림의 각 상자에 해당하는 구성 요소를 설치하고,
6단계에서는 컨트롤러가 만드는 두 리소스를 살펴봅니다. 7단계에서는 WVA가 지표를 비교할 때 쓰는 임계값을 설정합니다.

## 0단계. 환경 준비

KServe LLMInferenceService와 함께 동작하는 Gateway 구성 요소를 갖춘 Kind 클러스터를 준비하고,
아래에서 사용할 네임스페이스를 만듭니다. 환경 구성은 위 링크에서 확인할 수 있습니다.
이 단계는 다시 실행해도 안전합니다.

<!-- tut:setup -->

```bash run
# Generated from tutorial.yaml by `./tut sync` — do not edit by hand.
export KSERVE_VERSION="${KSERVE_VERSION:-v0.20.0}"
export NS="${NS:-llmisvc-autoscaling}"
export REPO_ROOT="$(git rev-parse --show-toplevel)"
source "$REPO_ROOT/tools/local-config.sh"   # your settings in .tut.env, if any
export TUT_LIB="$REPO_ROOT/lib"
# pinned CLI tools of the environment, for this shell only
export PATH="$REPO_ROOT/.tools/kind/v0.30.0:$REPO_ROOT/.tools/kubectl/v1.34.13:$REPO_ROOT/.tools/helm/v3.16.3:$REPO_ROOT/.tools/cloud-provider-kind/v0.12.0:$PATH"
# what this tutorial needs from the environment (env_options in tutorial.yaml)
TUT_ENV_TYPES=llmisvc TUT_ENV_MODE=standard TUT_ENV_KEDA=false "$REPO_ROOT/envs/kind-kserve/v1/setup.sh"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
cd "$REPO_ROOT/tutorials/llmisvc-autoscaling"
```

<!-- /tut -->

## 1단계. LLMInferenceService 배포

다른 LLMInferenceService 튜토리얼에서 사용하는 구성으로 시작합니다. `replicas: 1`을 설정하고,
CPU에서 동작하는 vLLM Pod 1개로 `facebook/opt-125m`을 서빙합니다.
UI에서 LLMInferenceService 학습 경로를 따라오면 모든 튜토리얼이 같은 네임스페이스를 공유합니다.
LLMInferenceService가 이미 실행 중이므로 이 단계는 건너뜁니다.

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

LLMInferenceService가 `Ready` 상태가 될 때까지 기다립니다. 모델을 내려받고 CPU에서 vLLM을 시작하는 데 몇 분이 걸립니다.

```bash verify
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=900s
```

## 2단계. Prometheus 설치 및 vLLM 지표 수집

자동 확장 과정의 모든 구성 요소가 Prometheus와 통신합니다. WVA는 Prometheus에서 vLLM 지표를 읽고,
KEDA는 WVA가 계산한 값을 같은 곳에서 읽습니다.
이 환경에는 모니터링 구성 요소가 없으므로 `monitoring` 네임스페이스에 kube-prometheus-stack을 설치합니다.
아래 확인 명령을 로컬에서 실행할 수 있도록 Prometheus를 NodePort의 30091번 포트로도 노출합니다.

<!-- tut:use monitoring-stack -->

<!-- Copied from llmisvc-monitoring (tut:define monitoring-stack) by `./tut sync` — do not edit by hand. -->

```bash run
PROM_STACK_VERSION="${PROM_STACK_VERSION:-93.6.1}"
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts --force-update
helm repo update prometheus-community

helm upgrade --install prometheus prometheus-community/kube-prometheus-stack \
  --version "$PROM_STACK_VERSION" \
  -n monitoring --create-namespace \
  --set grafana.service.type=NodePort \
  --set grafana.service.nodePort=30090 \
  --wait --timeout 10m

# Prometheus itself on NodePort 30091
kubectl patch svc prometheus-kube-prometheus-prometheus -n monitoring \
  -p '{"spec":{"type":"NodePort","ports":[{"name":"http-web","port":9090,"targetPort":9090,"nodePort":30091}]}}'
```

이 차트가 설치하는 것 중 여기서 중요한 것은 세 가지입니다. **Prometheus operator**는
ServiceMonitor 객체를 지켜보다가 Prometheus의 수집 설정으로 바꿉니다. **Prometheus**
서버는 15초마다 대상에서 메트릭을 수집해 저장합니다. **Grafana**는 그 값을 그래프로
그립니다. 설치 중에 Helm이 `unrecognized format "int32"` 같은 경고를 출력하는데, 차트의
스키마에서 나오는 것이고 설치에는 영향이 없습니다.

Helm은 operator와 Grafana가 준비될 때까지만 기다립니다. Prometheus 서버는 operator가
잠시 뒤에 만드는 StatefulSet이므로 이것도 기다립니다.

```bash verify retry=10 delay=15
kubectl rollout status statefulset prometheus-prometheus-kube-prometheus-prometheus -n monitoring --timeout=300s
kubectl rollout status deployment prometheus-grafana -n monitoring --timeout=300s
```

<!-- /tut -->

ServiceMonitor는 Prometheus가 15초마다 vLLM Service의 `http` 포트(8000번)에서 지표를 수집하도록 설정합니다.
이 차트로 설치한 Prometheus는 모든 네임스페이스에서 `release: prometheus` 레이블이 붙은 ServiceMonitor를 사용합니다.

```bash run
kubectl apply -f manifests/servicemonitor.yaml -n "$NS"
```

<details>
<summary>manifests/servicemonitor.yaml</summary>

<!-- tut:include manifests/servicemonitor.yaml -->

```yaml
# Scrapes vLLM (port "http", 8000) of the LLMInferenceService in this namespace.
apiVersion: monitoring.coreos.com/v1
kind: ServiceMonitor
metadata:
  name: kserve-llmisvc-vllm
  labels:
    release: prometheus   # kube-prometheus-stack selects ServiceMonitors by its release name
spec:
  selector:
    matchLabels:
      app.kubernetes.io/part-of: llminferenceservice
  endpoints:
  - port: http
    path: /metrics
    interval: 15s
    scheme: http
```

<!-- /tut -->

</details>

이 튜토리얼의 확인 명령은 WVA와 KEDA가 사용하는 것과 같은 쿼리로 Prometheus를 조회합니다.
`prom_query`는 NodePort로 PromQL 쿼리를 보내고 결과를 한 줄에 하나씩 출력합니다.
값을 먼저 표시하고, 해당하는 Pod가 있으면 그 이름을 뒤에 표시합니다.

```bash run
NODE_IP=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
prom_query() {
  curl -s "http://${NODE_IP}:30091/api/v1/query" --data-urlencode "query=$1" | python3 -c 'import json, sys
for r in json.load(sys.stdin)["data"]["result"]:
    print(r["value"][1], r["metric"].get("pod", ""))'
}
echo "Prometheus: http://${NODE_IP}:30091"
```

WVA가 읽을 두 지표가 모두 있어야 합니다. 각 지표는 vLLM Pod마다 한 줄씩 표시됩니다.
오퍼레이터가 동작하고 설정을 다시 불러와 처음으로 지표를 수집하기까지 1~2분이 걸리므로 확인 명령은 재시도합니다.
요청이 없으면 두 값은 모두 `0`입니다.
`vllm:kv_cache_usage_perc`는 Pod의 KV 캐시 사용률(0~1)입니다. KV 캐시는 vLLM이 처리 중인 요청의 토큰을 보관하는 메모리입니다.
`vllm:num_requests_waiting`은 vLLM이 요청을 받았지만 다른 요청을 처리하느라 아직 계산을 시작하지 못한 요청의 수입니다.

```bash verify retry=20 delay=15
prom_query "vllm:kv_cache_usage_perc{namespace=\"$NS\"}" | grep demo-model-kserve
prom_query "vllm:num_requests_waiting{namespace=\"$NS\"}" | grep demo-model-kserve
```

다음과 같이 출력됩니다. Pod 이름은 실행 환경마다 다릅니다.

```text
0 demo-model-kserve-5dcc4d85cf-jlfjp
0 demo-model-kserve-5dcc4d85cf-jlfjp
```

## 3단계. KEDA 설치

KEDA(Kubernetes Event-Driven Autoscaling)는 외부에서 가져온 값을 기준으로 워크로드의 복제본 수를 조정합니다.
여기서는 Prometheus를 조회한 결과를 사용합니다.
ScaledObject에 이 설정을 지정하면 KEDA가 일반 HPA를 만들고 그 값을 외부 지표로 제공합니다.
이 환경의 설치 기능은 KEDA와 InferenceService 컨트롤러를 함께 설치합니다.
이 튜토리얼에서는 InferenceService 컨트롤러가 필요 없으므로 차트를 직접 설치합니다.
`KEDA_VERSION`은 현재 KServe 버전에 맞춰 KServe 설치 스크립트에서 사용하는 버전입니다(`kserve-deps.env`).

`--set` 줄 3개는 각 KEDA Pod가 *요청하는* CPU를 차트 기본값인 100m에서 10m로 낮춥니다. CPU 요청량은 Pod의 실제 사용량과 별개로 스케줄러가 노드에서 확보하는 양입니다. CPU가 4개인 머신에서는 환경과 모델이 이미 노드의 CPU 대부분을 확보한 상태입니다. 8단계의 두 번째 vLLM Pod에는 남은 CPU 중 200m가 필요합니다.

```bash run
KEDA_VERSION="${KEDA_VERSION:-2.18.0}"
helm repo add kedacore https://kedacore.github.io/charts --force-update
helm repo update kedacore
helm upgrade --install keda kedacore/keda --version "$KEDA_VERSION" \
  -n keda --create-namespace --wait --timeout 5m \
  --set resources.operator.requests.cpu=10m \
  --set resources.metricServer.requests.cpu=10m \
  --set resources.webhooks.requests.cpu=10m
```

`keda` 네임스페이스에서는 Deployment 3개가 실행됩니다. 오퍼레이터는 ScaledObject를 감시하고 HPA를 만듭니다.
지표 API 서버는 HPA가 조회하는 값을 제공하며, 나머지 Deployment는 어드미션 웹훅을 실행합니다.

```bash verify retry=10 delay=10
kubectl wait --for=condition=Established crd/scaledobjects.keda.sh --timeout=60s
kubectl rollout status deployment keda-operator -n keda --timeout=120s
kubectl rollout status deployment keda-operator-metrics-apiserver -n keda --timeout=120s
```

## 4단계. WVA 설치

WVA는 LLM 서빙 상태를 판단하는 구성 요소입니다. llm-d 프로젝트에서 제공하는 별도의 컨트롤러이며,
KServe는 WVA가 처리할 VariantAutoscaling을 만들지만(6단계) WVA 자체는 설치하지 않습니다.

### 4-1. Prometheus용 HTTPS 프록시

WVA는 URL이 `https://`로 시작하는 Prometheus에만 연결합니다. 실제로
`http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090`을 지정하자 WVA Pod가 시작 도중
`TLS configuration validation failed - HTTPS is required` 오류를 내고 중단됐습니다.
2단계에서 설치한 Prometheus는 암호화되지 않은 HTTP를 사용하므로 앞에 간단한 TLS 프록시를 둡니다.
Pod가 시작할 때 초기화 컨테이너가 자체 서명 인증서를 만듭니다. nginx는 이 인증서로 9443번 포트에서
HTTPS 연결을 받고 Prometheus의 9090번 포트로 전달합니다.

```bash run
kubectl apply -n monitoring -f manifests/prom-tls-proxy.yaml
kubectl rollout status deployment prom-tls-proxy -n monitoring --timeout=180s
```

<details>
<summary>manifests/prom-tls-proxy.yaml</summary>

<!-- tut:include manifests/prom-tls-proxy.yaml -->

```yaml
# An HTTPS front for the Prometheus of the monitoring stack, which serves plain
# HTTP. WVA only talks to a Prometheus whose URL starts with https://.
# The init container writes a self-signed certificate; nginx terminates TLS on
# 9443 and forwards to Prometheus on 9090.
apiVersion: v1
kind: ConfigMap
metadata:
  name: prom-tls-proxy-config
data:
  nginx.conf: |
    events { worker_connections 1024; }
    http {
      server {
        listen 9443 ssl;
        ssl_certificate /etc/nginx/certs/tls.crt;
        ssl_certificate_key /etc/nginx/certs/tls.key;
        location / {
          proxy_pass http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090;
        }
      }
    }
---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: prom-tls-proxy
  labels:
    app: prom-tls-proxy
spec:
  replicas: 1
  selector:
    matchLabels:
      app: prom-tls-proxy
  template:
    metadata:
      labels:
        app: prom-tls-proxy
    spec:
      initContainers:
        - name: gen-cert
          image: docker.io/alpine/openssl:3.5.4
          command: ["sh", "-c"]
          args:
            - |
              openssl req -x509 -newkey rsa:2048 -keyout /certs/tls.key -out /certs/tls.crt \
                -days 365 -nodes -subj '/CN=prom-tls-proxy.monitoring.svc'
          volumeMounts:
            - name: certs
              mountPath: /certs
      containers:
        - name: nginx
          image: docker.io/library/nginx:1.29.3-alpine
          ports:
            - containerPort: 9443
          readinessProbe:
            tcpSocket:
              port: 9443
            periodSeconds: 3
          volumeMounts:
            - name: certs
              mountPath: /etc/nginx/certs
              readOnly: true
            - name: config
              mountPath: /etc/nginx/nginx.conf
              subPath: nginx.conf
      volumes:
        - name: certs
          emptyDir: {}
        - name: config
          configMap:
            name: prom-tls-proxy-config
---
apiVersion: v1
kind: Service
metadata:
  name: prom-tls-proxy
spec:
  selector:
    app: prom-tls-proxy
  ports:
    - port: 9443
      targetPort: 9443
```

<!-- /tut -->

</details>

### 4-2. WVA 컨트롤러

KServe 설치 스크립트와 같은 설정으로 차트를 설치하되, Prometheus URL은 프록시 주소로 지정합니다.
`insecureSkipVerify=true`를 설정하면 WVA가 자체 서명 인증서를 받아들입니다.
`namespaceScoped=false`를 설정하면 `wva-system`의 WVA 인스턴스 1개가 모든 네임스페이스의 VariantAutoscaling을 처리합니다.
차트에는 예제 모델용 VariantAutoscaling, HPA, vLLM Service를 만드는 기능도 있습니다.
여기서는 LLMInferenceService 컨트롤러가 이 리소스들을 만들므로 `enabled=false` 설정 3개로 해당 기능을 끕니다.
`wva.metrics.secure=false`를 설정하면 WVA가 자체 `/metrics`를 암호화되지 않은 HTTP로 제공합니다.
차트에 포함된 ServiceMonitor는 암호화되지 않은 HTTP로 지표를 수집합니다.
나머지 설정(`serviceAccountName`, `monitoringNamespace`, `llmd.namespace`)은 KServe 설치 스크립트와 같은 값으로 전달합니다.
이 튜토리얼의 동작은 이 설정들의 역할에 의존하지 않습니다. `WVA_VERSION` 역시 `kserve-deps.env`에 지정된 버전입니다.

```bash run
WVA_VERSION="${WVA_VERSION:-0.7.0}"
helm upgrade --install llm-d-wva oci://ghcr.io/llm-d/workload-variant-autoscaler \
  --version "$WVA_VERSION" \
  -n wva-system --create-namespace \
  --set controller.enabled=true \
  --set wva.enabled=true \
  --set wva.replicaCount=1 \
  --set wva.namespaceScoped=false \
  --set wva.prometheus.baseURL="https://prom-tls-proxy.monitoring.svc:9443" \
  --set wva.prometheus.tls.insecureSkipVerify=true \
  --set wva.prometheus.serviceAccountName=prometheus-kube-prometheus-prometheus \
  --set wva.prometheus.monitoringNamespace=monitoring \
  --set wva.metrics.secure=false \
  --set va.enabled=false \
  --set hpa.enabled=false \
  --set vllmService.enabled=false \
  --set llmd.namespace=wva-system \
  --wait --timeout 5m
```

WVA는 자신이 결정한 복제본 수를 자체 `/metrics` 엔드포인트에 지표로 공개합니다. 차트에는 이 지표를 수집할 ServiceMonitor가 포함돼 있습니다.
Prometheus는 `release: prometheus` 레이블이 붙은 ServiceMonitor만 사용하므로(2단계) 이 레이블을 추가합니다.
레이블이 없으면 Prometheus가 `wva_desired_replicas`를 수집하지 않아 KEDA가 이 값을 읽을 수 없습니다.
이 ServiceMonitor는 10초마다 지표를 수집합니다. 명령을 다시 실행하면 레이블이 이미 있으므로 `not labeled`가 출력됩니다.

```bash run
kubectl label servicemonitor llm-d-wva-workload-variant-autoscaler-metrics-monitor \
  -n wva-system release=prometheus --overwrite
```

컨트롤러가 실행 중이고, 차트가 컨트롤러에서 사용할 리소스의 CRD를 설치했는지 확인합니다.

```bash verify retry=10 delay=10
kubectl rollout status deployment -n wva-system -l control-plane=controller-manager --timeout=120s
kubectl wait --for=condition=Established crd/variantautoscalings.llmd.ai --timeout=60s
```

## 5단계. LLMInferenceService 컨트롤러에 Prometheus 주소 설정

컨트롤러가 ScaledObject를 만들 때 Prometheus 트리거에 조회할 Prometheus의 주소를 넣어야 합니다.
컨트롤러는 `kserve` 네임스페이스의 ConfigMap `inferenceservice-config`에서 `autoscaling-wva-controller-config` 키를 읽어 주소를 가져옵니다.
KEDA는 암호화되지 않은 HTTP로도 조회할 수 있으므로 프록시를 거치지 않고 Prometheus Service의 주소를 직접 지정합니다.

클러스터의 모든 LLMInferenceService가 이 ConfigMap을 공유합니다. 정리 단계에서 이 키를 제거합니다.

```bash run
kubectl patch configmap inferenceservice-config -n kserve --type merge \
  -p '{"data":{"autoscaling-wva-controller-config":"{\"prometheus\":{\"url\":\"http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090\"}}"}}'
kubectl rollout restart deployment llmisvc-controller-manager -n kserve
kubectl rollout status deployment llmisvc-controller-manager -n kserve --timeout=180s
```

컨트롤러를 재시작해야 하는 이유가 하나 더 있습니다. 컨트롤러는 시작할 때 VariantAutoscaling과 ScaledObject의 CRD가 있는지 한 번만 확인합니다.
CRD가 있어야 컨트롤러가 생성하는 해당 종류의 리소스를 감시합니다(KServe 소스의 `pkg/controller/v1alpha2/llmisvc/controller.go`).
여기서는 컨트롤러가 이미 시작한 뒤에 두 CRD를 설치했습니다.

```bash verify
kubectl get configmap inferenceservice-config -n kserve \
  -o jsonpath='{.data.autoscaling-wva-controller-config}' | grep 'prometheus-kube-prometheus-prometheus.monitoring.svc:9090'
```

LLMInferenceService를 만들거나 변경하는 요청은 모두 컨트롤러 Pod에서 실행하는 어드미션 웹훅을 거칩니다.
웹훅의 제한 시간은 요청당 10초입니다. 이 튜토리얼을 실행했을 때 재시작 직후 `scaling`이 포함된 첫 요청은
제한 시간을 넘겨 `failed calling webhook ... context deadline exceeded` 오류로 실패했습니다.
두 번째 요청부터는 웹훅이 0.3초 만에 응답했습니다. (`scaling`이 없는 요청에는 즉시 응답했습니다. 원인은 조사하지 않았습니다.)
따라서 다음 단계의 매니페스트를 저장하지 않고 먼저 웹훅에 보내 봅니다.
성공하면 다음 단계로 넘어갑니다. 첫 시도에 성공할 수도 있습니다.

```bash verify retry=18 delay=10
kubectl apply --dry-run=server -f manifests/llmisvc-autoscale-cpu.yaml -n "$NS"
```

## 6단계. `replicas`를 `scaling`으로 교체

LLMInferenceService에서 바꾸는 부분은 하나뿐입니다. `replicas: 1`을 제거하고 `scaling`을 추가합니다.
두 필드가 모두 복제본 수를 결정하므로 동시에 설정하면 API가 요청을 거부합니다.

```bash run
diff manifests/llmisvc-cpu.yaml manifests/llmisvc-autoscale-cpu.yaml || true
kubectl apply -f manifests/llmisvc-autoscale-cpu.yaml -n "$NS"
```

```text
9c9,15
<   replicas: 1
---
>   scaling:
>     minReplicas: 1
>     maxReplicas: 3
>     wva:
>       keda:
>         pollingInterval: 15
>         cooldownPeriod: 120
```

| 필드 | 값 | 의미 |
|---|---|---|
| `scaling.minReplicas` | 1 | Pod를 최소 1개 유지합니다. |
| `scaling.maxReplicas` | 3 | Pod 수를 최대 3개로 제한합니다. |
| `scaling.wva` | | WVA가 복제본 수를 결정합니다. `scaling`을 설정하려면 이 필드가 필요합니다. |
| `scaling.wva.keda` | | KEDA가 WVA의 값을 HPA에 전달합니다. `scaling.wva.hpa`를 선택하면 HPA를 KEDA 없이 사용하므로 지표를 제공할 Prometheus Adapter가 필요합니다(KServe API 레퍼런스 참조). 두 필드 중 하나만 설정해야 합니다. |
| `wva.keda.pollingInterval` | 15 | KEDA가 15초마다 Prometheus를 조회합니다. |
| `wva.keda.cooldownPeriod` | 120 | KEDA가 복제본을 0개로 줄이기 전에 기다리는 시간입니다. `minReplicas: 1`이므로 이 튜토리얼에서는 복제본이 0개로 줄지 않아 이 설정이 적용될 일이 없습니다. 복제본을 줄이는 속도를 늦추는 설정으로 생각하기 쉬워 매니페스트에 넣었습니다. 9단계에서 이 설정이 축소 시점에 영향을 주지 않는 것을 확인합니다. |

<details>
<summary>manifests/llmisvc-autoscale-cpu.yaml</summary>

<!-- tut:include manifests/llmisvc-autoscale-cpu.yaml -->

```yaml
apiVersion: serving.kserve.io/v1alpha2
kind: LLMInferenceService
metadata:
  name: demo-model
spec:
  model:
    uri: "hf://facebook/opt-125m"
    name: facebook/opt-125m
  scaling:
    minReplicas: 1
    maxReplicas: 3
    wva:
      keda:
        pollingInterval: 15
        cooldownPeriod: 120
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

### 생성된 리소스 확인

약 30초 안에 리소스 3개가 나타납니다. 확인 명령에서 `NotFound`가 나오면 재시도합니다.
처음 두 리소스는 컨트롤러가 만들고, 세 번째 리소스는 KEDA가 ScaledObject에 맞춰 만듭니다.

```bash verify retry=12 delay=5
kubectl get variantautoscaling demo-model-kserve-va -n "$NS"
kubectl get scaledobject demo-model-kserve-keda -n "$NS"
kubectl get hpa keda-hpa-demo-model-kserve-keda -n "$NS"
```

다음은 리소스가 나타나고 몇 초 뒤에 확인한 출력 예입니다. 생성 직후에는 일부 열이 비어 있거나
`Unknown` 또는 `<unknown>`으로 표시될 수 있습니다. HPA에 `REPLICAS 0`이 표시될 수도 있습니다.
이때는 WVA와 KEDA가 아직 값을 확인하기 전이며, Pod는 그대로 실행 중입니다. 상태가 안정된 뒤의 출력은 이 단계 끝에서 확인합니다.

```text
NAME                   TARGET              MODEL               MIN   MAX   OPTIMIZED   METRICSREADY   AGE
demo-model-kserve-va   demo-model-kserve   facebook/opt-125m   1     3     1           True           35s
NAME                     SCALETARGETKIND      SCALETARGETNAME     MIN   MAX   READY   ACTIVE   FALLBACK   PAUSED   TRIGGERS     AUTHENTICATIONS   AGE
demo-model-kserve-keda   apps/v1.Deployment   demo-model-kserve   1     3     True    False    False      False    prometheus                     35s
NAME                              REFERENCE                      TARGETS     MINPODS   MAXPODS   REPLICAS   AGE
keda-hpa-demo-model-kserve-keda   Deployment/demo-model-kserve   0/1 (avg)   1         3         1          35s
```

- **VariantAutoscaling `demo-model-kserve-va`**는 WVA에 `facebook/opt-125m`을 서빙하는 Deployment `demo-model-kserve`를
  감시하고 복제본 수를 1~3개 범위에서 결정하도록 지시합니다. `OPTIMIZED`는 WVA가 현재 원하는 복제본 수입니다.
  WVA가 `wva_desired_replicas` 지표로 공개하는 값과 같으며, 사람이 확인할 수 있도록 표시합니다.
  이 열을 읽는 구성 요소는 없으며, KEDA는 지표를 읽습니다.
  `METRICSREADY: True`는 WVA가 Prometheus에서 2단계의 vLLM 지표를 찾았다는 뜻입니다.
  `False`가 계속 표시되면 2단계의 ServiceMonitor를 확인합니다.
- **ScaledObject `demo-model-kserve-keda`**는 KEDA에 Prometheus 트리거 하나를 기준으로 같은 Deployment의
  복제본 수를 1~3개 범위에서 조정하도록 지시합니다. `READY: True`는 KEDA가 이 설정을 받아 트리거를 구성했다는 뜻입니다.
  `ACTIVE`는 트리거가 현재 0보다 큰 값을 반환하는지 나타냅니다. WVA가 계산한 값이 전달되면 `True`가 됩니다.
  KEDA는 복제본을 0개로 줄일지, 또는 0개에서 늘릴지 판단할 때만 이 값을 사용합니다.
- **HPA `keda-hpa-demo-model-kserve-keda`**는 실제로 Deployment의 복제본 수를 바꿉니다.
  `TARGETS`는 ‘Pod당 지표 값 / 목표값’ 형식입니다. WVA가 공개한 값을 Prometheus가 수집하고 KEDA가 읽기 전까지는
  `0/1`이 표시되고, 이후에는 `1/1 (avg)`로 바뀝니다.

ScaledObject의 트리거가 WVA 쪽과 KEDA 쪽을 연결합니다. 설정을 출력해 확인합니다.

```bash run
kubectl get scaledobject demo-model-kserve-keda -n "$NS" \
  -o jsonpath='query:         {.spec.triggers[0].metadata.query}{"\n"}serverAddress: {.spec.triggers[0].metadata.serverAddress}{"\n"}threshold:     {.spec.triggers[0].metadata.threshold}{"\n"}'
```

```text
query:         wva_desired_replicas{variant_name="demo-model-kserve-va",exported_namespace="llmisvc-autoscaling"}
serverAddress: http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090
threshold:     1
```

- `query`는 WVA가 게시한 값 중 이 VariantAutoscaling에 해당하는 값만 조회합니다.
  Prometheus는 지표를 수집한 Pod의 네임스페이스(`wva-system`)를 `namespace`에 넣고,
  WVA가 지정한 레이블은 `exported_namespace`로 옮깁니다. 그래서 쿼리에는 `exported_namespace`를 사용합니다.
- `serverAddress`는 5단계에서 지정한 URL입니다.
- `threshold: 1`을 설정하면 지표 값이 그대로 복제본 수가 됩니다. HPA는 ‘지표 값 ÷ Pod 수’가
  1 이하가 될 때까지 Pod를 늘립니다. 따라서 `wva_desired_replicas = 2`이면 HPA가 원하는 Pod 수는 2개입니다.

```bash verify
kubectl get scaledobject demo-model-kserve-keda -n "$NS" -o jsonpath='{.spec.triggers[0].metadata.query}' \
  | grep "wva_desired_replicas{variant_name=\"demo-model-kserve-va\",exported_namespace=\"$NS\"}"
```

LLMInferenceService는 이 상태를 `ScalingReady`라는 조건 하나로 표시합니다. Prometheus에서 조회한 지표 값은 `1`입니다.
목표 복제본 수는 1개이고 실제로도 1개가 실행 중입니다. WVA가 처음 복제본 수를 결정하고 Prometheus가 그 값을 수집하기까지 최대 1분이 걸립니다.

```bash verify retry=20 delay=15
kubectl wait --for=condition=ScalingReady llminferenceservice/demo-model -n "$NS" --timeout=60s
prom_query "wva_desired_replicas{exported_namespace=\"$NS\"}" | awk '{v = $1} END {print "wva_desired_replicas:", (v == "" ? "not in Prometheus yet" : v); exit !(v == 1)}'
```

이제 지표가 모든 구성 요소에 전달됩니다. 세 리소스의 상태를 다시 확인합니다.

```bash run
kubectl get variantautoscaling,scaledobject,hpa -n "$NS"
```

```text
NAME                                              TARGET              MODEL               MIN   MAX   OPTIMIZED   METRICSREADY   AGE
variantautoscaling.llmd.ai/demo-model-kserve-va   demo-model-kserve   facebook/opt-125m   1     3     1           True           49s

NAME                                          SCALETARGETKIND      SCALETARGETNAME     MIN   MAX   READY   ACTIVE   FALLBACK   PAUSED   TRIGGERS     AUTHENTICATIONS   AGE
scaledobject.keda.sh/demo-model-kserve-keda   apps/v1.Deployment   demo-model-kserve   1     3     True    True     False      False    prometheus                     49s

NAME                                                                  REFERENCE                      TARGETS     MINPODS   MAXPODS   REPLICAS   AGE
horizontalpodautoscaler.autoscaling/keda-hpa-demo-model-kserve-keda   Deployment/demo-model-kserve   1/1 (avg)   1         3         1          48s
```

부하가 없을 때의 정상 상태입니다. WVA가 원하는 복제본 수는 1개(`OPTIMIZED`)이고, KEDA의 트리거가 그 값을 반환합니다(`ACTIVE: True`).
복제본 1개가 실행 중이며, HPA가 보는 Pod당 지표 값과 목표값은 모두 1입니다(`TARGETS 1/1`).
1~2분이 지나도 `TARGETS`가 `<unknown>/1`이나 `0/1`이면 KEDA까지 값이 전달되지 않는 상태입니다.
4단계에서 WVA의 ServiceMonitor에 붙인 레이블과 5단계에서 지정한 URL을 확인합니다.

## 7단계. 작은 모델에 맞춰 임계값 낮추기

WVA는 30초마다 모델을 서빙하는 vLLM Pod 각각에 대해 2단계의 두 지표가 최근 1분 동안 기록한 최댓값을 Prometheus에서 조회합니다.
1분이라는 조회 범위는 WVA 쿼리에 지정돼 있습니다(WVA 소스의 `internal/collector/registration/saturation.go`).
30초는 이번 설치에서 로그로 확인한 분석 주기입니다. 이 튜토리얼에서는 두 시간 설정을 그대로 사용합니다.

```text
max by (pod) (max_over_time(vllm:kv_cache_usage_perc{namespace="...",model_name="..."}[1m]))
max by (pod) (max_over_time(vllm:num_requests_waiting{namespace="...",model_name="..."}[1m]))
```

WVA는 조회한 값을 ConfigMap에 있는 수치 4개와 비교합니다.

```bash run
kubectl get configmap llm-d-wva-workload-variant-autoscaler-wva-saturation-scaling-config \
  -n wva-system -o jsonpath='{.data.default}'
```

```text
kvCacheThreshold: 0.8
queueLengthThreshold: 5
kvSpareTrigger: 0.1
queueSpareTrigger: 3
```

8단계의 로그와 함께 보면 각 값이 어떤 뜻인지 알 수 있습니다.

- Pod의 KV 캐시 사용률이 `kvCacheThreshold` 이상이거나 대기열의 요청 수가 `queueLengthThreshold` 이상이면
  해당 Pod는 **포화 상태**입니다.
- 포화 상태에 이르지 않은 Pod의 **여유 용량**은 각 임계값에서 현재 값을 뺀 값입니다.
  KV 캐시 여유는 `kvCacheThreshold`에서 KV 캐시 사용률을 빼고, 대기열 여유는 `queueLengthThreshold`에서 대기 요청 수를 뺍니다.
  요청이 없는 Pod의 여유는 임계값과 같습니다. 기본값을 사용하면 WVA 로그에 `avgSpareKv=0.8`과 `avgSpareQueue=5`가 표시됩니다.
- 평균 KV 캐시 여유가 `kvSpareTrigger` 미만이거나 평균 대기열 여유가 `queueSpareTrigger` 미만이면 WVA는 **복제본 1개 추가**를 요청합니다.
  모든 Pod가 포화 상태면 여유는 0입니다.

이 값들은 `default` 항목에 있으며, 이 WVA가 처리하는 모든 모델에 적용됩니다.
차트 값의 `wva.capacityScaling.overrides`에서 모델별로 설정할 수도 있습니다. 이 튜토리얼에서는 모델별 설정을 사용하지 않습니다.

기본값에서는 Pod가 KV 캐시의 70%(0.8 - 0.1)를 채우거나 대기 중인 요청이 2개를 넘어야 WVA가 반응합니다.
이 모델은 그 수준에 이르지 않습니다. `facebook/opt-125m`은 매우 작고 Pod에는 KV 캐시가 1 GiB 있습니다(`VLLM_CPU_KVCACHE_SPACE`).
이 튜토리얼을 실행했을 때 요청 50개를 동시에 보냈지만 KV 캐시 사용률은 최대 37%였고, 대기한 요청은 없었습니다.
vLLM이 모든 요청을 배치 하나로 처리했기 때문입니다.
그래서 이 구성에서는 기본 임계값으로 확장이 일어나지 않습니다. 기본값은 KV 캐시 용량이 병목이 되는 GPU 기반 대형 모델에 맞춰져 있습니다.

8단계에서 부하를 주면 확장 기준을 일찍 넘도록 임계값을 낮춥니다.
이 환경에서는 KV 캐시가 천천히 찹니다. Prometheus에서 처음 30초 안에 사용률 5%를 관측했고, 1분 30초 뒤에는 30%를 관측했습니다.
부하는 2분 동안 이어집니다. `kvCacheThreshold: 0.30`과 `kvSpareTrigger: 0.25`를 설정하면
KV 캐시 여유가 0.25 미만, 즉 사용률이 5%를 넘은 뒤 첫 분석에서 WVA가 반응합니다.
임계값만 0.30으로 낮추고 `kvSpareTrigger`를 0.1로 유지하면 사용률이 20%에 이르는 시점인 부하 시작 약 1분 뒤에 반응합니다.
`kvCacheThreshold`가 `kvSpareTrigger`보다 작으면 WVA가 설정을 거부합니다.
대기열 관련 값 두 개도 같은 비율로 낮춥니다. 이 튜토리얼에서는 대기하는 요청이 없어 두 값이 영향을 주지 않습니다.
실제 모델에서는 응답이 느려지기 전에 Pod가 감당할 수 있는 부하를 기준으로 임계값을 정합니다.
그 방법은 이 튜토리얼에서 다루지 않습니다.

```bash run
PATCHED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
kubectl patch configmap llm-d-wva-workload-variant-autoscaler-wva-saturation-scaling-config \
  -n wva-system --type merge \
  -p '{"data":{"default":"kvCacheThreshold: 0.30\nqueueLengthThreshold: 3\nkvSpareTrigger: 0.25\nqueueSpareTrigger: 2\n"}}'
```

| 설정 | 기본값 | 여기서 사용할 값 | 의미 |
|---|---|---|---|
| `kvCacheThreshold` | 0.80 | 0.30 | KV 캐시 사용률이 30% 이상이면 Pod가 포화 상태입니다. |
| `kvSpareTrigger` | 0.10 | 0.25 | 평균 KV 캐시 여유가 0.25 미만이면 복제본을 1개 추가합니다. |
| `queueLengthThreshold` | 5 | 3 | 대기 요청이 3개 이상이면 Pod가 포화 상태입니다. |
| `queueSpareTrigger` | 3 | 2 | 평균 대기열 여유가 요청 2개분 미만이면 복제본을 1개 추가합니다. |

WVA는 ConfigMap을 감시하므로 재시작 없이 새 값을 사용합니다.
다음 분석 결과를 보면 요청이 없는 Pod의 여유가 새 임계값과 같은 `0.3`과 `3`으로 표시됩니다.
확인 명령은 ConfigMap을 변경한 시각(`PATCHED_AT`) 이후의 분석 결과만 대상으로 삼습니다.

```bash verify retry=12 delay=10
kubectl logs -n wva-system -l control-plane=controller-manager --since=5m --tail=-1 \
  | awk -v t="$PATCHED_AT" '$1 >= t' \
  | grep "Saturation analysis completed" | grep '"avgSpareKv": 0.3, "avgSpareQueue": 3' | tail -n 1
```

```text
... Saturation analysis completed {"modelID": "facebook/opt-125m", "totalReplicas": 1, "nonSaturated": 1, "avgSpareKv": 0.3, "avgSpareQueue": 3, "shouldScaleUp": false, "scaleUpReason": "", "scaleDownSafe": false}
```

`scaleDownSafe`는 WVA가 복제본을 하나 제거해도 되는지 판단한 결과입니다.
WVA는 포화 상태에 이르지 않은 Pod가 현재 처리하는 부하를 Pod 1개가 줄어든 상태에서 나눠 처리한다고 가정하고 여유를 계산합니다.
계산한 두 여유가 각각의 기준값 이상이면 복제본을 제거해도 안전합니다(WVA 소스의 `internal/saturation/analyzer.go`).
복제본이 1개뿐이면 제거 후 부하를 처리할 Pod가 없으므로 항상 `false`입니다. 9단계에서 `true`로 바뀝니다.

## 8단계. 요청을 보내고 확장 과정 확인

클러스터 안의 Pod에서 Gateway를 거쳐 0.2초 간격으로 요청 50개를 보냅니다.
각 요청은 서로 다른 프롬프트를 사용하고 응답은 최대 300토큰으로 제한합니다.
Pod는 각 응답의 HTTP 상태 코드를 출력하며 약 2분 동안 백그라운드에서 실행됩니다.
아래 명령으로 그동안 각 구성 요소가 부하에 어떻게 대응하는지 확인합니다.

```bash run
GATEWAY_SVC=$(kubectl get svc -n envoy-gateway-system -l gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway -o jsonpath='{.items[0].metadata.name}').envoy-gateway-system.svc:80
kubectl delete pod load-test -n "$NS" --ignore-not-found
kubectl run -n "$NS" load-test --restart=Never --image=curlimages/curl:8.11.1 -- sh -c "
for i in \$(seq 1 50); do
  curl -s -o /dev/null -w '%{http_code}\n' --max-time 300 \
    \"http://${GATEWAY_SVC}/${NS}/demo-model/v1/completions\" \
    -H 'Content-Type: application/json' \
    -d \"{\\\"model\\\":\\\"facebook/opt-125m\\\",\\\"prompt\\\":\\\"Write a very long and detailed essay about the history of computing covering mainframes minicomputers personal computers and cloud computing topic \$i\\\",\\\"max_tokens\\\":300}\" &
  sleep 0.2
done
wait
echo 'load finished'
"
```

**1. KV 캐시가 찹니다.** 요청 50개가 동시에 처리되며, 대기하는 요청은 없습니다.
확인 명령은 `vllm:num_requests_running`과 `vllm:num_requests_waiting`을 KV 캐시 사용률과 함께 출력합니다.
처리 중인 요청은 50개 가까이에서 시작해 응답이 일찍 끝나는 요청이 빠지면서 천천히 줄어듭니다.
한 번의 실행에서는 49개, 44개, 40개, 35개 순으로 줄었습니다. 대기 요청 수는 0개를 유지합니다.
요청이 토큰을 하나 생성할 때마다 KV 캐시를 조금 더 사용합니다.
한 번의 실행에서 Prometheus에 기록된 사용률은 약 20초 뒤 7%, 50초 뒤 17%, 100초 뒤 29%, 종료 시점에 37%로 꾸준히 올랐습니다.
요청이 거의 동시에 끝나자 사용률은 다시 0으로 떨어졌습니다.
Prometheus는 15초마다 지표를 수집하므로 Pod의 실제 상태보다 항상 조금 늦게 반영합니다.
확인 명령은 Prometheus에 기록된 사용률이 5%를 넘을 때까지 기다립니다.
이때 KV 캐시 여유가 `kvSpareTrigger` 미만으로 떨어집니다.

```bash verify retry=20 delay=10
echo "running: $(prom_query "sum(vllm:num_requests_running{namespace=\"$NS\"})" | awk '{print $1}')  waiting: $(prom_query "sum(vllm:num_requests_waiting{namespace=\"$NS\"})" | awk '{print $1}')"
prom_query "max(max_over_time(vllm:kv_cache_usage_perc{namespace=\"$NS\"}[2m]))" | awk '{v = $1} END {print "peak KV cache use:", v + 0; exit !(v > 0.05)}'
```

**2. WVA가 복제본 2개를 요청합니다.** 사용률이 5%를 넘고 첫 분석에서 WVA가 `scale-up`을 결정하면
`wva_desired_replicas` 값이 1에서 2로 바뀝니다.
분석은 30초마다 실행되므로 부하가 시작된 뒤 1분 안에 이 결정이 내려집니다.
WVA는 한 번 결정할 때 복제본을 1개씩 추가합니다.

```bash verify retry=24 delay=10
test "$(prom_query "max(wva_desired_replicas{exported_namespace=\"$NS\"})" | awk '{print $1}')" -ge 2
kubectl logs -n wva-system -l control-plane=controller-manager --since=10m --tail=-1 \
  | grep -E 'Saturation analysis completed.*"shouldScaleUp": true|Processing decision.*"action": "scale-up"' | tail -n 2
```

```text
... Saturation analysis completed {"modelID": "facebook/opt-125m", "totalReplicas": 1, "nonSaturated": 1, "avgSpareKv": 0.1988455195162177, "avgSpareQueue": 3, "shouldScaleUp": true, "scaleUpReason": "KV spare Saturation low (0.199 < 0.250)", "scaleDownSafe": false}
... Processing decision for VA {"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "scale-up", "current": 1, "target": 2}
```

첫 줄은 분석 결과이고, 두 번째 줄은 결정입니다. 이때 Pod의 최대 KV 캐시 사용률은 10.1%였습니다.
여유는 0.30 - 0.101 = 0.199로, 기준값인 0.25보다 작았습니다.
사용률이 아직 30% 미만이라 포화 상태에 이르지 않은 Pod가 1개 남아 있습니다(`nonSaturated: 1`).
대기열도 요청 3개를 더 받을 수 있는 상태입니다. 여유 기준값을 두면 이렇게 첫 번째 Pod가 포화 상태에 이르기 전에
WVA가 두 번째 복제본을 요청할 수 있습니다.
부하가 이어져 사용률이 30%를 넘은 뒤 분석하면 `nonSaturated: 0`과 함께 두 여유가 모두 0으로 표시되며 확장 사유도 두 가지가 모두 표시됩니다.
실제로 대기한 요청은 없었지만, 포화 상태에 이르지 않은 Pod가 없으면 두 종류의 여유 모두 0으로 계산합니다.

**3. KEDA와 HPA가 새 값을 반영합니다.** 새 값이 반영되기까지 세 번의 짧은 대기 시간이 있습니다.
Prometheus는 10초마다 WVA 지표를 수집하고, KEDA는 15초마다 Prometheus를 조회합니다.
HPA는 Kubernetes의 기본 주기인 15초마다 KEDA의 지표 API에서 값을 읽습니다.
Pod 자체에서 나온 값이 아니므로 *외부 지표*라고 부릅니다.
HPA가 원하는 Pod당 지표 값은 1입니다. HPA는 확장할 때 기다리지 않으므로 지표 값 2를 읽는 즉시 Deployment의 복제본을 2개로 늘립니다.
이 튜토리얼을 실행했을 때는 WVA가 결정한 지 18초 뒤에 늘어났습니다. 세 대기 시간의 합은 최대 40초입니다.
부하를 주기 시작한 시점부터 계산할 때는 vLLM 지표 수집 주기인 15초와 WVA 분석 주기인 30초도 더합니다.
확장이 시작되기까지 30초~1분 30초가 걸립니다.

```bash verify retry=24 delay=10
test "$(kubectl get deployment demo-model-kserve -n "$NS" -o jsonpath='{.spec.replicas}')" -ge 2
kubectl get events -n "$NS" --field-selector reason=SuccessfulRescale \
  -o custom-columns=TIME:.lastTimestamp,MESSAGE:.message --no-headers | grep 'New size: 2' | tail -n 1 | cut -c1-70
```

```text
2026-11-28T20:31:50Z   New size: 2; reason: external metric s0-prometh
```

위에서 WVA가 결정을 내린 시각과 비교합니다. 이 실행에서는 각각 20:31:32와 20:31:50이었으며, 두 시각 모두 UTC입니다.

**4. 새 Pod가 준비됩니다.** 이 노드에서 새로 내려받을 것은 없지만, vLLM이 모델을 메모리에 올리는 데는 시간이 걸립니다.
이 튜토리얼을 실행했을 때는 약 2분 30초가 걸렸고, 그사이 2분간의 부하는 이미 끝났습니다.
모델 서버를 자동으로 확장할 때 복제본을 늘리기까지는 1분도 걸리지 않지만, 늘어난 Pod가 요청을 처리할 수 있기까지는 몇 분이 걸립니다.
그래서 자동 확장은 짧은 부하 급증에는 도움이 되지 않고 부하가 계속될 때 효과가 있습니다.
Pod가 준비되면 InferencePool이 레이블로 새 Pod를 선택하고 스케줄러가 두 Pod 모두에 요청을 보냅니다.

```bash verify retry=40 delay=15
test "$(kubectl get deployment demo-model-kserve -n "$NS" -o jsonpath='{.status.readyReplicas}')" -ge 2
kubectl get pods -n "$NS" -l app.kubernetes.io/name=demo-model,kserve.io/component=workload
```

`maxReplicas`가 3이고 첫 번째 Pod는 부하가 끝날 때까지 포화 상태지만, Deployment의 복제본 수는 2개에서 멈춥니다.
부하가 시작된 뒤 WVA가 내린 결정에서 그 이유를 확인할 수 있습니다.

```bash run
kubectl logs -n wva-system -l control-plane=controller-manager --since=6m --tail=-1 \
  | grep 'Processing decision' | cut -f1,5 | tail -n 10
```

```text
2026-11-28T20:31:02Z	{"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "no-change", "current": 1, "target": 1}
2026-11-28T20:31:32Z	{"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "scale-up", "current": 1, "target": 2}
2026-11-28T20:32:02Z	{"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "no-change", "current": 2, "target": 2}
2026-11-28T20:32:32Z	{"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "no-change", "current": 2, "target": 2}
2026-11-28T20:33:02Z	{"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "no-change", "current": 2, "target": 2}
2026-11-28T20:33:32Z	{"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "no-change", "current": 2, "target": 2}
2026-11-28T20:34:02Z	{"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "no-change", "current": 2, "target": 2}
```

한 번의 `scale-up` 이후에는 모든 결정이 `"current": 2, "target": 2`인 `no-change`입니다.
같은 시점의 분석에 `shouldScaleUp: true`가 계속 표시돼도 결과는 같습니다.
WVA가 요청한 복제본 조정이 진행 중이면 해당 모델의 복제본을 더 늘리거나 줄이지 않습니다.
Deployment의 Pod 수가 아직 목표에 도달하지 않았거나 지표를 아직 내보내지 않는 Pod가 하나라도 있으면 진행 중으로 봅니다
(WVA 소스의 `internal/saturation/analyzer.go`). 이렇게 하면 Pod 하나가 늦게 시작된다는 이유로 후속 분석에서 확장이 반복돼
Pod를 하나 더 추가한 뒤 또 하나를 추가하는 일을 막을 수 있습니다. 새 Pod가 지표를 내보내기 시작할 때는 이미 부하가 끝난 뒤입니다.
이 튜토리얼에서는 부하가 짧아 두 번째 Pod가 요청을 받는 모습이나 두 Pod를 모두 포화 상태로 만드는 부하에 어떻게 대응하는지는 확인할 수 없습니다.

## 9단계. 축소 과정 확인

이 시점에는 부하를 보내던 Pod의 실행이 끝났습니다. 로그에는 요청마다 HTTP 상태 코드가 하나씩 남고,
Pod 상태에는 실행이 끝난 시각이 기록됩니다.

```bash verify
kubectl wait --for=jsonpath='{.status.phase}'=Succeeded pod/load-test -n "$NS" --timeout=300s
echo "requests answered with 200: $(kubectl logs load-test -n "$NS" | grep -c '^200$') of 50"
test "$(kubectl logs load-test -n "$NS" | grep -c '^200$')" -ge 45
kubectl get pod load-test -n "$NS" -o jsonpath='load ended: {.status.containerStatuses[0].state.terminated.finishedAt}{"\n"}'
```

```text
pod/load-test condition met
requests answered with 200: 50 of 50
load ended: 2026-11-28T20:33:17Z
```

이제 두 가지 동작이 차례로 일어나며, 각각 걸리는 시간이 크게 다릅니다.

**1. WVA가 목표 복제본 수를 다시 1개로 줄입니다.** 두 가지 조건을 충족해야 합니다.
먼저 두 번째 Pod가 준비돼 지표를 내보내야 합니다. 그전까지는 WVA가 복제본 수를 변경하지 않습니다(8단계).
또한 복제본 1개를 제거해도 안전해야 합니다(`scaleDownSafe: true`, 7단계).
부하가 끝나도 최대 1분 동안은 WVA가 최근 1분의 최댓값을 계속 보게 됩니다.
그 뒤에는 두 Pod 모두 처리할 요청이 없으므로 Pod 하나로도 전체 부하를 감당할 수 있습니다.
이 튜토리얼을 실행했을 때는 부하가 끝난 20:33:17에서 약 1분이 지나 두 조건을 모두 충족했습니다.
새 Pod는 20:34:10쯤 준비됐고, 그다음 분석이 실행된 20:34:32에 WVA가 `scale-down`을 결정해
`wva_desired_replicas`가 다시 1이 됐습니다.

```bash verify retry=40 delay=15
test "$(prom_query "max(wva_desired_replicas{exported_namespace=\"$NS\"})" | awk '{print $1}')" = "1"
kubectl logs -n wva-system -l control-plane=controller-manager --since=10m --tail=-1 \
  | grep -E 'Saturation analysis completed.*"scaleDownSafe": true|Processing decision.*"action": "scale-down"' | tail -n 2
```

```text
... Saturation analysis completed {"modelID": "facebook/opt-125m", "totalReplicas": 2, "nonSaturated": 2, "avgSpareKv": 0.3, "avgSpareQueue": 3, "shouldScaleUp": false, "scaleUpReason": "", "scaleDownSafe": true}
... Processing decision for VA {"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "scale-down", "current": 2, "target": 1}
```

**2. HPA가 5분을 기다린 뒤 Pod를 제거합니다.** 이제 HPA가 확인하는 Pod당 지표 값은 0.5로, 목표값인 1보다 작습니다.
HPA는 처음 낮은 값을 읽었을 때 바로 축소하지 않습니다. 기본적으로 최근 300초 동안 자신이 권장한 복제본 수 중 가장 큰 값을 사용합니다.
이 300초가 축소를 위한 *안정화 구간*입니다. 잠깐 부하가 줄었다는 이유로 시작에 몇 분이나 걸린 Pod를 제거하는 일을 막습니다.
이 튜토리얼을 실행했을 때 WVA는 20:34:32에 `scale-down`을 결정했고, HPA는 약 5분 뒤인 20:39:35에 Pod를 제거했습니다.
두 시각 모두 클러스터가 출력한 UTC 기준입니다. 다른 실행에서는 4분 56초에서 5분 6초가 걸렸습니다.
300초에서 몇 초씩 차이가 나는 이유는 조사하지 않았습니다.
6단계의 `cooldownPeriod: 120`은 복제본을 0개로 줄일 때 적용되는 설정이므로 이 과정에는 영향을 주지 않습니다.
이 HPA에는 별도의 `behavior`가 없어 기본값인 300초가 적용됩니다.
시간을 바꾸려면 LLMInferenceService의 `scaling.wva.keda.advanced.horizontalPodAutoscalerConfig.behavior`에 설정합니다.
컨트롤러가 이 설정을 ScaledObject에 복사합니다(KServe 소스의 `scaling.go`). 이 튜토리얼에서는 해당 설정을 시험하지 않았습니다.
안정화 구간에 WVA가 다시 복제본 2개를 요청하면 HPA는 아직 Pod를 제거하지 않았으므로 2개를 그대로 유지합니다.

확인 명령은 Pod가 제거될 때까지 최대 약 10분 동안 기다립니다.

```bash verify retry=50 delay=15
test "$(kubectl get deployment demo-model-kserve -n "$NS" -o jsonpath='{.spec.replicas}')" = "1"
kubectl get events -n "$NS" --field-selector reason=SuccessfulRescale -o custom-columns=MESSAGE:.message --no-headers | grep 'New size: 1' | tail -n 1
```

```text
New size: 1; reason: All metrics below target
```

직접 실행했을 때의 두 시각을 비교합니다. WVA 로그에서 마지막 `scale-up` 이후 처음으로 `scale-down`을 결정한 시각과
HPA 이벤트가 기록된 시각을 확인합니다.

```bash run
kubectl logs -n wva-system -l control-plane=controller-manager --since=30m --tail=-1 \
  | awk '/Processing decision.*"action": "scale-up"/ {t = ""} /Processing decision.*"action": "scale-down"/ && t == "" {t = $1} END {print "WVA decided scale-down:", t}'
kubectl get events -n "$NS" --field-selector reason=SuccessfulRescale \
  -o custom-columns=TIME:.lastTimestamp,MESSAGE:.message --no-headers | grep 'New size: 1' | tail -n 1 | cut -c1-70
```

```text
WVA decided scale-down: 2026-11-28T20:34:32Z
2026-11-28T20:39:35Z   New size: 1; reason: All metrics below target
```

실시간으로 보려면 다른 터미널에서 다음 명령을 실행합니다.

```bash skip
watch -n 5 "kubectl get hpa,pods -n $NS"
```

## 10단계. `replicas`로 되돌리기

처음 사용한 매니페스트를 다시 적용합니다. `scaling`이 빠지고 `replicas: 1`이 다시 설정됩니다.
컨트롤러는 자신이 만든 VariantAutoscaling과 ScaledObject를 삭제하고, KEDA는 ScaledObject가 삭제되면 함께 만들었던 HPA를 삭제합니다.
LLMInferenceService에서 `ScalingReady` 조건도 사라집니다.

```bash run
kubectl apply -f manifests/llmisvc-cpu.yaml -n "$NS"
```

```bash verify retry=12 delay=5
LEFT=$(kubectl get variantautoscaling,scaledobject,hpa -n "$NS" -o name)
echo "scaling objects left: ${LEFT:-none}"
test -z "$LEFT"
test "$(kubectl get deployment demo-model-kserve -n "$NS" -o jsonpath='{.spec.replicas}')" = "1"
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=120s
```

```text
scaling objects left: none
llminferenceservice.serving.kserve.io/demo-model condition met
```

삭제에 몇 초가 걸리므로 처음 확인할 때는 리소스 3개가 모두 표시될 수 있습니다. 재시도하면 `none`이 출력됩니다.

## 정리

삭제 순서가 중요합니다. KEDA가 ScaledObject의 삭제를 마무리할 수 있도록 KEDA가 실행 중일 때 LLMInferenceService를 먼저 삭제합니다.
그다음 공유 ConfigMap에서 추가했던 키를 제거하고 컨트롤러를 재시작해 기존 설정으로 동작하게 합니다.
WVA, 프록시, KEDA, 모니터링 구성 요소를 제거합니다.
Helm은 WVA 차트가 설치한 CRD를 제거하지 않으므로 해당 CRD는 이름을 지정해 직접 삭제합니다.

```bash cleanup
kubectl delete pod load-test -n "$NS" --ignore-not-found
kubectl delete llminferenceservice demo-model -n "$NS" --ignore-not-found --wait=true
kubectl delete namespace "$NS" --ignore-not-found
kubectl patch configmap inferenceservice-config -n kserve --type merge \
  -p '{"data":{"autoscaling-wva-controller-config":null}}'
kubectl rollout restart deployment llmisvc-controller-manager -n kserve
kubectl rollout status deployment llmisvc-controller-manager -n kserve --timeout=180s
helm uninstall llm-d-wva -n wva-system --ignore-not-found --wait
kubectl delete namespace wva-system --ignore-not-found
kubectl delete crd variantautoscalings.llmd.ai --ignore-not-found
helm uninstall keda -n keda --ignore-not-found --wait
kubectl delete namespace keda --ignore-not-found
kubectl delete -n monitoring -f manifests/prom-tls-proxy.yaml --ignore-not-found
helm uninstall prometheus -n monitoring --ignore-not-found --wait
kubectl delete namespace monitoring --ignore-not-found
```

이 환경의 튜토리얼들은 같은 Kind 클러스터를 공유합니다.
모든 작업을 마치면 환경의 `teardown.sh`로 클러스터를 제거합니다.

## 배운 내용

- `spec.scaling`은 `replicas`를 대체합니다. 컨트롤러는 이 설정을 바탕으로 WVA에 지시할 VariantAutoscaling과
  KEDA에 지시할 ScaledObject를 만들고, KEDA가 HPA를 만듭니다. `scaling`을 제거하면 리소스 3개가 모두 삭제됩니다.
- WVA가 복제본 수를 결정하면 KEDA와 HPA가 그 결정을 적용합니다.
  WVA는 Prometheus에서 각 Pod의 KV 캐시와 대기열 지표를 읽어 `wva_desired_replicas`를 공개합니다.
  ScaledObject의 트리거는 `threshold: 1`로 이 지표를 해석하므로 HPA가 원하는 Pod 수는 지표 값과 같습니다.
  Prometheus가 두 차례 지표를 전달하므로 WVA의 ServiceMonitor 레이블과 두 Prometheus URL(WVA용 HTTPS, KEDA용 HTTP)을 올바르게 설정해야 합니다.
- KV 캐시 또는 대기열이 임계값에 도달하면 Pod는 포화 상태가 됩니다. 평균 여유가 기준값 미만으로 떨어지면 WVA가 복제본 1개를 추가합니다.
  기본 임계값(KV 캐시 사용률 80%, 대기 요청 5개)은 GPU에서 실행하는 대형 모델에 맞춰져 있습니다.
  KV 캐시가 1 GiB인 `facebook/opt-125m`에 요청 50개를 동시에 보내도 사용률은 최대 37%였으므로
  확장 동작을 관찰하기 위해 임계값을 낮췄습니다.
- 확장은 빠르고 축소는 느리며, 각각의 시점은 서로 다른 구성 요소가 결정합니다.
  확장할 때는 WVA가 30초마다 분석하고 KEDA가 15초마다 값을 조회하며, 이후 vLLM이 시작되는 데 몇 분이 걸립니다.
  축소할 때는 WVA가 새 Pod의 지표를 기다린 뒤 복제본이 1개 줄어도 부하를 감당할 수 있을 때만 축소를 결정합니다.
  그 뒤 HPA의 300초 안정화 구간이 지나면 Pod가 제거됩니다.
