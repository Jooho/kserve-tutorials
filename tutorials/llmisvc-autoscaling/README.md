# Scale With the Load - WVA and KEDA Autoscaling

<!-- tut:header -->

<!-- Generated from tutorial.yaml by `./tut sync` — do not edit by hand. -->
> **Status:** 🚧 draft · **Tested with KServe:** v0.20.0 · **Environment:** [`kind-kserve/v1`](../../envs/kind-kserve/v1/) · **GPU:** not required
>
> 🌐 [한국어](README.ko.md)

<!-- /tut -->

An LLMInferenceService with `replicas: 1` keeps one vLLM Pod whatever the load.
With `scaling` in its place, three more parts decide how many Pods run:
**WVA** (Workload Variant Autoscaler) reads the vLLM metrics and works out how
many replicas are needed, **KEDA** carries that number to a
HorizontalPodAutoscaler (**HPA**), and the HPA changes the Deployment. This
tutorial installs them, switches the service to `scaling`, sends a load and
follows the number from the model server to the new Pod and back.

Why three parts and not one? The HPA is what Kubernetes itself offers for
changing the replicas of a Deployment within a minimum and a maximum, but it
only knows CPU and memory by itself; any other number has to be served to it
through a metrics API. KEDA is such a server: it fetches a number from
Prometheus and hands it to an HPA it creates. Neither of them knows what "a
model server is full" means. WVA does: it reads the vLLM metrics and turns
them into one number, the replicas it wants. It leaves the scaling itself to
the two parts that already do that well. A *variant*, in WVA's name, is one
way of serving a model: here the one Deployment `demo-model-kserve`. WVA can
weigh several variants of the same model (say, two kinds of GPU) against each
other by cost; this tutorial has one.

> **Key question:** how does an LLMInferenceService react to load on its own,
> and what decides when Pods are added and removed?

What you will learn:

- What `spec.scaling` makes the controller create, and that it replaces
  `replicas`: the two cannot be set together.
- Who does what: WVA decides the number of replicas from the KV cache and the
  queue of every Pod, publishes it as the metric `wva_desired_replicas`, and
  KEDA and the HPA act on that metric. Prometheus sits between all of them.
- How WVA decides that a Pod is saturated, and why its default thresholds
  never fire for this small model on CPU.
- Why Pods are added within a minute but removed only minutes after the load
  ended, and which part sets each of those times.

<a href="images/autoscaling-overview.svg" target="_blank"><img src="images/autoscaling-overview.svg" width="720" alt="The controller creates a VariantAutoscaling and a ScaledObject from spec.scaling. Prometheus scrapes the vLLM Pods; WVA reads those metrics through an HTTPS proxy and publishes wva_desired_replicas; KEDA reads that metric and drives an HPA, which sets the replicas of the Deployment."></a>

Click the picture to open it at full size. The numbers 1 to 6 are the order in
which a change in load travels, and every arrow points the way the number
moves (Prometheus does not call WVA or KEDA: they ask it, and the answer
travels along the arrow). The steps below build that chain piece by piece:
Steps 2 to 4 the boxes, Step 6 the two objects the controller creates, Step 7
the thresholds WVA compares with.

## Step 0: Environment

This prepares a Kind cluster with KServe LLMInferenceService and its gateway
stack (see the environment link above) and creates the namespace used below. It
is safe to run again.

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

## Step 1: Deploy the LLMInferenceService

Start from the service the other LLMInferenceService tutorials use: one vLLM
Pod on CPU that serves `facebook/opt-125m`, with `replicas: 1`. If you follow
the LLMInferenceService learning path in the UI, all its tutorials share one
namespace, so the service is already running and this step is skipped.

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

Wait until the service reports `Ready`. Downloading the model and starting vLLM
on CPU takes a few minutes.

```bash verify
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=900s
```

## Step 2: Install Prometheus and scrape vLLM

Every part of the autoscaling chain talks to Prometheus: WVA reads the vLLM
metrics from it, and KEDA reads WVA's answer from it. The environment has no
monitoring stack, so install kube-prometheus-stack into the namespace
`monitoring`; Prometheus is also exposed on NodePort 30091 so the checks below
can query it from your machine.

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

The chart installs three things that matter here: the **Prometheus
operator**, which watches ServiceMonitor objects and turns them into Prometheus
scrape configuration; the **Prometheus** server, which scrapes the targets
every 15 seconds and stores the numbers; and **Grafana**, which draws them.
Helm prints warnings such as `unrecognized format "int32"` while it installs;
they come from the chart's schema and do not affect the install.

Helm waits for the operator and Grafana. The Prometheus server itself is a
StatefulSet that the operator creates a moment later; wait for it too:

```bash verify retry=10 delay=15
kubectl rollout status statefulset prometheus-prometheus-kube-prometheus-prometheus -n monitoring --timeout=300s
kubectl rollout status deployment prometheus-grafana -n monitoring --timeout=300s
```

<!-- /tut -->

A ServiceMonitor tells Prometheus to scrape the vLLM Service (port `http`,
8000) every 15 seconds. This chart's Prometheus uses the ServiceMonitors of
every namespace that carry the label `release: prometheus`.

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

The checks in this tutorial ask Prometheus the same questions WVA and KEDA
ask. `prom_query` sends a PromQL query through the NodePort and prints one
line per result: the value, then the Pod it belongs to (if any).

```bash run
NODE_IP=$(kubectl get nodes -o jsonpath='{.items[0].status.addresses[?(@.type=="InternalIP")].address}')
prom_query() {
  curl -s "http://${NODE_IP}:30091/api/v1/query" --data-urlencode "query=$1" | python3 -c 'import json, sys
for r in json.load(sys.stdin)["data"]["result"]:
    print(r["value"][1], r["metric"].get("pod", ""))'
}
echo "Prometheus: http://${NODE_IP}:30091"
```

The two metrics WVA will read must be there, one line per vLLM Pod. The
operator, the configuration reload and the first scrape take a minute or two,
so the check retries. With no requests both values are `0`:
`vllm:kv_cache_usage_perc` is the share of the Pod's KV cache in use (0 to 1;
the KV cache is the memory in which vLLM keeps the tokens of the requests it is
working on), and `vllm:num_requests_waiting` is the number of requests vLLM
has accepted but not started to compute yet, because it is busy with others.

```bash verify retry=20 delay=15
prom_query "vllm:kv_cache_usage_perc{namespace=\"$NS\"}" | grep demo-model-kserve
prom_query "vllm:num_requests_waiting{namespace=\"$NS\"}" | grep demo-model-kserve
```

Expected output (the Pod name differs):

```text
0 demo-model-kserve-5dcc4d85cf-jlfjp
0 demo-model-kserve-5dcc4d85cf-jlfjp
```

## Step 3: Install KEDA

KEDA (Kubernetes Event-Driven Autoscaling) scales a workload from a number it
fetches somewhere: here, from a Prometheus query. You describe that in a
ScaledObject; KEDA then creates an ordinary HPA and serves the number to it as
an external metric. The environment could install KEDA, but only together
with the InferenceService controller, which this tutorial does not need, so
install the chart directly. `KEDA_VERSION` is the version KServe's own
installer uses for this KServe version (`kserve-deps.env`).

The three `--set` lines lower the CPU each KEDA Pod *requests* from the
chart's 100m to 10m. A request is what the scheduler reserves on the node,
not what the Pod uses. On a machine with 4 CPUs the environment and the model
already reserve most of the node, and the second vLLM Pod of Step 8 needs
200m of what is left.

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

Three Deployments run in the namespace `keda`: the operator, which watches
ScaledObjects and creates the HPAs; the metrics API server, which the HPA asks
for the numbers; and the admission webhooks.

```bash verify retry=10 delay=10
kubectl wait --for=condition=Established crd/scaledobjects.keda.sh --timeout=60s
kubectl rollout status deployment keda-operator -n keda --timeout=120s
kubectl rollout status deployment keda-operator-metrics-apiserver -n keda --timeout=120s
```

## Step 4: Install WVA

WVA is the part that knows about LLM serving. It is a separate controller
from the llm-d project; KServe creates the object it works on (a
VariantAutoscaling, Step 6) but does not install it.

### 4-1. An HTTPS front for Prometheus

WVA refuses a Prometheus whose URL does not start with `https://`. We tried:
given `http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090`, its
Pod stops at start with
`TLS configuration validation failed - HTTPS is required`. The Prometheus of
Step 2 serves plain HTTP, so put a small TLS proxy in front of it: an nginx
that listens on 9443 with a self-signed certificate (written by an init
container when the Pod starts) and forwards to Prometheus on 9090.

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

### 4-2. The WVA controller

Install the chart with the settings KServe's installer uses, except for the
Prometheus URL, which points at the proxy. `insecureSkipVerify=true` makes WVA
accept the self-signed certificate. `namespaceScoped=false` lets one WVA in
`wva-system` serve the VariantAutoscalings of every namespace. The chart can
also create a VariantAutoscaling, an HPA and a vLLM Service of its own for a
demo model; the three `enabled=false` settings turn those off, because here
the LLMInferenceService controller creates them. `wva.metrics.secure=false`
makes WVA serve its own `/metrics` over plain HTTP, which is how the chart's
ServiceMonitor scrapes it. The remaining settings (`serviceAccountName`,
`monitoringNamespace`, `llmd.namespace`) are passed as KServe's installer
passes them; this tutorial does not depend on what they do. `WVA_VERSION` is
again the one from `kserve-deps.env`.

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

WVA publishes its decisions as metrics on its own `/metrics` endpoint, and
the chart brings a ServiceMonitor for it. Prometheus only uses ServiceMonitors
labelled `release: prometheus` (Step 2), so add that label; without it
`wva_desired_replicas` never reaches Prometheus and KEDA has nothing to read.
That ServiceMonitor scrapes every 10 seconds. (Run a second time, the command
prints `not labeled`: the label is already there.)

```bash run
kubectl label servicemonitor llm-d-wva-workload-variant-autoscaler-metrics-monitor \
  -n wva-system release=prometheus --overwrite
```

The controller runs, and the chart installed the CRD of the object it works
on:

```bash verify retry=10 delay=10
kubectl rollout status deployment -n wva-system -l control-plane=controller-manager --timeout=120s
kubectl wait --for=condition=Established crd/variantautoscalings.llmd.ai --timeout=60s
```

## Step 5: Tell the LLMInferenceService controller where Prometheus is

The controller writes the ScaledObject, and a ScaledObject with a Prometheus
trigger needs the address of the Prometheus to ask. The controller takes it
from the key `autoscaling-wva-controller-config` of the ConfigMap
`inferenceservice-config` in the namespace `kserve`. KEDA has no objection to
plain HTTP, so this is the Prometheus Service itself, not the proxy.

This ConfigMap is shared by every LLMInferenceService in the cluster. The
cleanup removes the key again.

```bash run
kubectl patch configmap inferenceservice-config -n kserve --type merge \
  -p '{"data":{"autoscaling-wva-controller-config":"{\"prometheus\":{\"url\":\"http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090\"}}"}}'
kubectl rollout restart deployment llmisvc-controller-manager -n kserve
kubectl rollout status deployment llmisvc-controller-manager -n kserve --timeout=180s
```

The restart is needed for a second reason as well: the controller checks once,
when it starts, whether the VariantAutoscaling and ScaledObject CRDs exist,
and only then watches the objects it creates of those kinds (KServe source,
`pkg/controller/v1alpha2/llmisvc/controller.go`). Both CRDs were installed
after it started.

```bash verify
kubectl get configmap inferenceservice-config -n kserve \
  -o jsonpath='{.data.autoscaling-wva-controller-config}' | grep 'prometheus-kube-prometheus-prometheus.monitoring.svc:9090'
```

The controller Pod also serves the admission webhook that every
LLMInferenceService passes through when it is created or changed, with a
limit of 10 seconds per request. After a restart, the first request that
carries `scaling` did not make that limit in our runs: it failed with
`failed calling webhook ... context deadline exceeded`, and from the second
request on the webhook answered in 0.3 seconds. (A request without `scaling`
was answered at once; we did not look for the cause.) So send the next step's
manifest through the webhook once without storing anything, and go on when
that works (it may well work at the first try):

```bash verify retry=18 delay=10
kubectl apply --dry-run=server -f manifests/llmisvc-autoscale-cpu.yaml -n "$NS"
```

## Step 6: Replace `replicas` with `scaling`

The only change to the LLMInferenceService: `replicas: 1` goes, `scaling`
comes. The API rejects a service that sets both, because they would be two
answers to the same question.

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

| Field | Value | Meaning |
|---|---|---|
| `scaling.minReplicas` | 1 | never fewer than one Pod |
| `scaling.maxReplicas` | 3 | never more than three |
| `scaling.wva` | | WVA decides the number of replicas. `scaling` must have it |
| `scaling.wva.keda` | | KEDA carries WVA's number to the HPA. The other choice is `scaling.wva.hpa`: an HPA without KEDA, which then needs a Prometheus Adapter to serve the metric (KServe API reference); exactly one of the two must be set |
| `wva.keda.pollingInterval` | 15 | KEDA asks Prometheus every 15 seconds |
| `wva.keda.cooldownPeriod` | 120 | how long KEDA waits before it scales to zero. With `minReplicas: 1` nothing here goes to zero, so it plays no part in this tutorial; it is in the manifest because it is the setting people expect to slow the scale down, and Step 9 shows that it does not |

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

### What the controller created

Three objects appear within about half a minute (the check retries while
they are `NotFound`). The controller creates the first two; KEDA creates the
third for the ScaledObject.

```bash verify retry=12 delay=5
kubectl get variantautoscaling demo-model-kserve-va -n "$NS"
kubectl get scaledobject demo-model-kserve-keda -n "$NS"
kubectl get hpa keda-hpa-demo-model-kserve-keda -n "$NS"
```

Output of one run, some seconds after they appeared. Right after they are
created some columns are still empty, `Unknown` or `<unknown>`, and the HPA
can show `REPLICAS 0`: WVA and KEDA have not looked yet. Nothing happened to
the Pod. The settled state follows at the end of this step.

```text
NAME                   TARGET              MODEL               MIN   MAX   OPTIMIZED   METRICSREADY   AGE
demo-model-kserve-va   demo-model-kserve   facebook/opt-125m   1     3     1           True           35s
NAME                     SCALETARGETKIND      SCALETARGETNAME     MIN   MAX   READY   ACTIVE   FALLBACK   PAUSED   TRIGGERS     AUTHENTICATIONS   AGE
demo-model-kserve-keda   apps/v1.Deployment   demo-model-kserve   1     3     True    False    False      False    prometheus                     35s
NAME                              REFERENCE                      TARGETS     MINPODS   MAXPODS   REPLICAS   AGE
keda-hpa-demo-model-kserve-keda   Deployment/demo-model-kserve   0/1 (avg)   1         3         1          35s
```

- **VariantAutoscaling `demo-model-kserve-va`** is the order to WVA: watch
  the Deployment `demo-model-kserve` that serves `facebook/opt-125m`, between 1
  and 3 replicas. `OPTIMIZED` is the number of replicas WVA wants right now:
  the same number it publishes as the metric `wva_desired_replicas`, shown
  here for people. Nothing reads this column; KEDA reads the metric. And `METRICSREADY: True` says WVA found the vLLM metrics of Step 2 in
  Prometheus. If it stays `False`, check the ServiceMonitor of Step 2.
- **ScaledObject `demo-model-kserve-keda`** is the order to KEDA: scale the
  same Deployment between 1 and 3 from one Prometheus trigger. `READY: True`
  says KEDA accepted it and built the trigger. `ACTIVE` says whether the
  trigger currently returns a value above zero; it turns `True` once WVA's
  number has arrived. KEDA uses it only to decide about scaling to and from
  zero.
- **HPA `keda-hpa-demo-model-kserve-keda`** is what actually changes the
  Deployment. Its `TARGETS` reads "metric value per Pod / target": `0/1`
  until WVA's number has reached Prometheus and KEDA has read it, then
  `1/1 (avg)`.

The trigger of the ScaledObject is where the two halves meet. Print it:

```bash run
kubectl get scaledobject demo-model-kserve-keda -n "$NS" \
  -o jsonpath='query:         {.spec.triggers[0].metadata.query}{"\n"}serverAddress: {.spec.triggers[0].metadata.serverAddress}{"\n"}threshold:     {.spec.triggers[0].metadata.threshold}{"\n"}'
```

```text
query:         wva_desired_replicas{variant_name="demo-model-kserve-va",exported_namespace="llmisvc-autoscaling"}
serverAddress: http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090
threshold:     1
```

- `query` asks for the number WVA published for exactly this
  VariantAutoscaling. The label is `exported_namespace`, not `namespace`:
  Prometheus puts the namespace of the scraped Pod (`wva-system`) into
  `namespace` and moves the label WVA itself set to `exported_namespace`.
- `serverAddress` is the URL from Step 5.
- `threshold: 1` is the trick that turns a metric into a replica count. The
  HPA adds Pods until "value divided by number of Pods" is at most 1, so the
  number of Pods it wants is the value itself: `wva_desired_replicas = 2`
  means two Pods.

```bash verify
kubectl get scaledobject demo-model-kserve-keda -n "$NS" -o jsonpath='{.spec.triggers[0].metadata.query}' \
  | grep "wva_desired_replicas{variant_name=\"demo-model-kserve-va\",exported_namespace=\"$NS\"}"
```

The service says the same in one condition, `ScalingReady`, and the metric is
in Prometheus with the value `1`: one replica wanted, one running. WVA's first
decision and its first scrape take up to a minute.

```bash verify retry=20 delay=15
kubectl wait --for=condition=ScalingReady llminferenceservice/demo-model -n "$NS" --timeout=60s
prom_query "wva_desired_replicas{exported_namespace=\"$NS\"}" | awk '{v = $1} END {print "wva_desired_replicas:", (v == "" ? "not in Prometheus yet" : v); exit !(v == 1)}'
```

Now the chain is connected end to end. Look at the three objects again:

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

This is the healthy idle state: WVA wants 1 (`OPTIMIZED`), KEDA's trigger
returns it (`ACTIVE: True`), and the HPA sees 1 per Pod against a target of 1
(`TARGETS 1/1`) with one replica. If `TARGETS` stays `<unknown>/1` or `0/1`
for more than a minute or two, the number is not reaching KEDA: check the
label on WVA's ServiceMonitor (Step 4) and the URL of Step 5.

## Step 7: Lower the thresholds for this small model

Every 30 seconds WVA asks Prometheus, for every vLLM Pod of the model, for the
peak of the last minute of the two metrics from Step 2. The one-minute window
is written into WVA's queries (WVA source,
`internal/collector/registration/saturation.go`); the 30 seconds are what its
log shows in this install. This tutorial changes neither.

```text
max by (pod) (max_over_time(vllm:kv_cache_usage_perc{namespace="...",model_name="..."}[1m]))
max by (pod) (max_over_time(vllm:num_requests_waiting{namespace="...",model_name="..."}[1m]))
```

It compares them with four numbers in a ConfigMap:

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

Read with the log lines of Step 8, they mean:

- A Pod is **saturated** when its KV cache use is at or above
  `kvCacheThreshold` or its queue is at or above `queueLengthThreshold`.
- For the Pods that are not saturated, the **spare** capacity is the distance
  to those limits: `kvCacheThreshold - KV cache use` and
  `queueLengthThreshold - queue`. An idle Pod has the full distance: with the
  defaults, `avgSpareKv=0.8` and `avgSpareQueue=5` in WVA's log.
- WVA asks for **one more replica** when the average spare KV cache falls
  below `kvSpareTrigger` or the average spare queue below `queueSpareTrigger`.
  When no Pod is left unsaturated, the spare is 0.

These values are the `default` entry: they hold for every model this WVA
serves. The chart also takes per-model entries (`wva.capacityScaling.overrides`
in its values), which this tutorial does not use.

With the defaults a Pod must fill 70% of its KV cache (0.8 - 0.1) or have more
than two requests waiting before WVA reacts. This model does not get there:
`facebook/opt-125m` is tiny and the Pod has 1 GiB of KV cache
(`VLLM_CPU_KVCACHE_SPACE`). In our run 50 requests at once filled 37% of it at
the peak and none of them waited, because vLLM runs them all in one batch. So
on this setup the default thresholds never fire; they are made for large models
on GPUs, where the KV cache is the scarce resource.

Lower them so that the load of Step 8 crosses them early. The KV cache fills
slowly here (Prometheus sees 5% within the first half minute and 30% after a
minute and a half), and the load lasts two minutes. With
`kvCacheThreshold: 0.30` and `kvSpareTrigger: 0.25` WVA reacts as soon as the
spare falls below 0.25, that is above 5% use: at its first analysis after
that. Lowering only the threshold to 0.30 and keeping the trigger at 0.1
would react at 20%, about a minute into the load. `kvCacheThreshold` must not
be smaller than `kvSpareTrigger`, or WVA rejects the configuration. The two
queue values are lowered in the same proportion, but no request waits in this
tutorial, so they play no part. For a real model
you would pick the thresholds from what its Pods can take before answers
become slow; that is outside this tutorial.

```bash run
PATCHED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
kubectl patch configmap llm-d-wva-workload-variant-autoscaler-wva-saturation-scaling-config \
  -n wva-system --type merge \
  -p '{"data":{"default":"kvCacheThreshold: 0.30\nqueueLengthThreshold: 3\nkvSpareTrigger: 0.25\nqueueSpareTrigger: 2\n"}}'
```

| Setting | Default | Here | Meaning |
|---|---|---|---|
| `kvCacheThreshold` | 0.80 | 0.30 | a Pod is saturated from 30% KV cache use |
| `kvSpareTrigger` | 0.10 | 0.25 | one more replica when the average spare KV cache is below 0.25 |
| `queueLengthThreshold` | 5 | 3 | a Pod is saturated from 3 waiting requests |
| `queueSpareTrigger` | 3 | 2 | one more replica when the average spare queue is below 2 |

WVA watches the ConfigMap and uses the new values without a restart. Its next
analysis shows them: the idle Pod now has a spare of `0.3` and `3`, the new
limits. The check only accepts an analysis made after the patch
(`PATCHED_AT`).

```bash verify retry=12 delay=10
kubectl logs -n wva-system -l control-plane=controller-manager --since=5m --tail=-1 \
  | awk -v t="$PATCHED_AT" '$1 >= t' \
  | grep "Saturation analysis completed" | grep '"avgSpareKv": 0.3, "avgSpareQueue": 3' | tail -n 1
```

```text
... Saturation analysis completed {"modelID": "facebook/opt-125m", "totalReplicas": 1, "nonSaturated": 1, "avgSpareKv": 0.3, "avgSpareQueue": 3, "shouldScaleUp": false, "scaleUpReason": "", "scaleDownSafe": false}
```

`scaleDownSafe` is the other half of WVA's rule, the one for removing a
replica. WVA works out what would happen without one replica: the load the
unsaturated Pods carry now, spread over one Pod fewer. Removing is safe when
the spare that would be left is still at or above both triggers (WVA source,
`internal/saturation/analyzer.go`). With a single replica it is always
`false`: nobody would be left to carry the load. It becomes `true` in Step 9.

## Step 8: Send a load and follow the scale up

Send 50 requests, 0.2 s apart, each with a different prompt and up to 300
tokens of answer, from a Pod inside the cluster through the Gateway. The Pod
prints the HTTP status of every answer and runs in the background for about
two minutes; the checks below watch the chain while it works.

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

**1. The KV cache fills.** All 50 requests run at once and none waits: the
check prints `vllm:num_requests_running` and `vllm:num_requests_waiting` next
to the KV cache. Running starts near 50 and falls slowly as answers that end
early drop out (49, 44, 40, 35 in one run); waiting stays 0. Every token the
requests produce takes a little more KV cache. In one run
Prometheus showed the use climbing steadily: 7% after about 20 seconds, 17%
after 50, 29% after 100 and 37% at the end, when the requests finished almost
together and it fell back to 0. (Prometheus scrapes every 15 seconds, so it
is always a little behind the Pod.) The check waits until Prometheus has seen
more than 5%, the point where the spare falls below `kvSpareTrigger`.

```bash verify retry=20 delay=10
echo "running: $(prom_query "sum(vllm:num_requests_running{namespace=\"$NS\"})" | awk '{print $1}')  waiting: $(prom_query "sum(vllm:num_requests_waiting{namespace=\"$NS\"})" | awk '{print $1}')"
prom_query "max(max_over_time(vllm:kv_cache_usage_perc{namespace=\"$NS\"}[2m]))" | awk '{v = $1} END {print "peak KV cache use:", v + 0; exit !(v > 0.05)}'
```

**2. WVA wants two replicas.** Its next analysis after that point decides
`scale-up` and `wva_desired_replicas` changes from 1 to 2. With one analysis
every 30 seconds that is within the first minute of the load. WVA adds one
replica per decision.

```bash verify retry=24 delay=10
test "$(prom_query "max(wva_desired_replicas{exported_namespace=\"$NS\"})" | awk '{print $1}')" -ge 2
kubectl logs -n wva-system -l control-plane=controller-manager --since=10m --tail=-1 \
  | grep -E 'Saturation analysis completed.*"shouldScaleUp": true|Processing decision.*"action": "scale-up"' | tail -n 2
```

```text
... Saturation analysis completed {"modelID": "facebook/opt-125m", "totalReplicas": 1, "nonSaturated": 1, "avgSpareKv": 0.1988455195162177, "avgSpareQueue": 3, "shouldScaleUp": true, "scaleUpReason": "KV spare Saturation low (0.199 < 0.250)", "scaleDownSafe": false}
... Processing decision for VA {"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "scale-up", "current": 1, "target": 2}
```

The first line is the analysis, the second the decision. The Pod's peak KV
cache use was 10.1% at that moment, so its spare was 0.30 - 0.101 = 0.199,
below the trigger of 0.25. The Pod is not saturated yet (`nonSaturated: 1`,
it is under 30%) and the queue has its full spare of 3: WVA asks for the
second replica before the first one is full, which is what the spare trigger
is for. An analysis that falls later in the load, past 30%, shows
`nonSaturated: 0`, both spares at 0 and both reasons, although no request
ever waited: with no unsaturated Pod left there is no spare of either kind.

**3. KEDA and the HPA follow.** The new value has three short waits ahead:
Prometheus scrapes WVA every 10 seconds, KEDA polls Prometheus every 15, and
the HPA, which asks KEDA's metrics API for the value (an *external metric*:
one that does not come from the Pods themselves), looks every 15 seconds,
the Kubernetes default. The HPA wants "value per Pod" to be 1 and raises the
Deployment to 2 as soon as it sees the 2: an HPA does not wait before it
scales up. In our run that was 18 seconds after WVA's decision; the three
waits add up to 40 at most. Counted from the start of the load, add vLLM's
scrape (15 seconds) and WVA's analysis (30): the reaction takes between half
a minute and a minute and a half.

```bash verify retry=24 delay=10
test "$(kubectl get deployment demo-model-kserve -n "$NS" -o jsonpath='{.spec.replicas}')" -ge 2
kubectl get events -n "$NS" --field-selector reason=SuccessfulRescale \
  -o custom-columns=TIME:.lastTimestamp,MESSAGE:.message --no-headers | grep 'New size: 2' | tail -n 1 | cut -c1-70
```

```text
2026-11-28T20:31:50Z   New size: 2; reason: external metric s0-prometh
```

Compare the time with the one of WVA's decision above (both in UTC):
20:31:32 and 20:31:50 in our run.

**4. The new Pod becomes ready.** It downloads nothing new on this node, but
vLLM still needs time to load the model: about two and a half minutes in our
run. By then the two-minute load is over. That is the honest picture of
autoscaling a model server: the reaction takes under a minute, the new
capacity takes minutes, so it helps with a load that lasts, not with a short
burst. Once the Pod is ready the InferencePool selects it by its labels and
the scheduler sends requests to both.

```bash verify retry=40 delay=15
test "$(kubectl get deployment demo-model-kserve -n "$NS" -o jsonpath='{.status.readyReplicas}')" -ge 2
kubectl get pods -n "$NS" -l app.kubernetes.io/name=demo-model,kserve.io/component=workload
```

The Deployment stops at 2 although `maxReplicas` is 3 and the first Pod
stays saturated until the load ends. WVA's decisions since the load began
show why:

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

After the one `scale-up` every decision is `no-change` with
`"current": 2, "target": 2`, also while the analysis next to it still says
`shouldScaleUp: true`. While a scaling it asked for is under way (the
Deployment does not have the wanted number of Pods yet, or a Pod is not
reporting metrics yet) WVA makes no further change for that model, in either
direction (WVA source, `internal/saturation/analyzer.go`). That keeps one long
start from being answered with a second and a third Pod. When the new Pod
reports, the load is gone. This tutorial's load is too short to show the
second Pod taking requests, or what a load that saturates both Pods leads to.

## Step 9: Follow the scale down

The load Pod has finished by now. Its log has one HTTP status per request,
and the Pod's status says when it ended:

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

Two things have to happen now, and they take very different times.

**1. WVA goes back to one replica.** Two conditions must hold. The second
Pod must be ready and reporting metrics: until then WVA changes nothing
(Step 8). And removing one replica must be safe (`scaleDownSafe: true`,
Step 7): for up to a minute after the load ended WVA still sees the peak of
the last minute, then both Pods are idle and one of them could carry
everything. In our run both held about a minute after the load ended
(20:33:17): the new Pod was ready around 20:34:10, the decision `scale-down`
came with the next analysis at 20:34:32, and `wva_desired_replicas` returned
to 1.

```bash verify retry=40 delay=15
test "$(prom_query "max(wva_desired_replicas{exported_namespace=\"$NS\"})" | awk '{print $1}')" = "1"
kubectl logs -n wva-system -l control-plane=controller-manager --since=10m --tail=-1 \
  | grep -E 'Saturation analysis completed.*"scaleDownSafe": true|Processing decision.*"action": "scale-down"' | tail -n 2
```

```text
... Saturation analysis completed {"modelID": "facebook/opt-125m", "totalReplicas": 2, "nonSaturated": 2, "avgSpareKv": 0.3, "avgSpareQueue": 3, "shouldScaleUp": false, "scaleUpReason": "", "scaleDownSafe": true}
... Processing decision for VA {"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "scale-down", "current": 2, "target": 1}
```

**2. The HPA waits five minutes, then removes the Pod.** The HPA sees "value
per Pod" at 0.5 now, below its target of 1, but an HPA does not scale down on
the first low reading: by default it uses the highest number of replicas it
wanted during the last 300 seconds (its *stabilization window* for scaling
down), so that a short dip does not throw away a Pod that took minutes to
start. In our run WVA decided `scale-down` at 20:34:32 and the HPA removed the
Pod at 20:39:35, five minutes later (both times in UTC, as the cluster prints
them); other runs gave between 4 min 56 s and 5 min 6 s. We did not chase the
few seconds around 300. `cooldownPeriod: 120` from Step 6 is not involved:
it is about scaling to zero. The 300 seconds are the HPA's default, and this
HPA has no `behavior` of its own. The place to change them is
`scaling.wva.keda.advanced.horizontalPodAutoscalerConfig.behavior` in the
LLMInferenceService, which the controller copies into the ScaledObject (KServe
source, `scaling.go`); we did not try it. If WVA asks for 2 again during
the window, the HPA simply keeps 2: nothing was removed yet.

The check waits for it, up to about ten minutes:

```bash verify retry=50 delay=15
test "$(kubectl get deployment demo-model-kserve -n "$NS" -o jsonpath='{.spec.replicas}')" = "1"
kubectl get events -n "$NS" --field-selector reason=SuccessfulRescale -o custom-columns=MESSAGE:.message --no-headers | grep 'New size: 1' | tail -n 1
```

```text
New size: 1; reason: All metrics below target
```

Take the two times of your own run and compare: the first `scale-down`
decision in WVA's log after the last `scale-up`, and the HPA's event.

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

To watch it live instead, in a second terminal:

```bash skip
watch -n 5 "kubectl get hpa,pods -n $NS"
```

## Step 10: Back to `replicas`

Apply the first manifest again: `scaling` goes, `replicas: 1` comes back. The
controller deletes the VariantAutoscaling and the ScaledObject it created, and
KEDA deletes the HPA with its ScaledObject. The `ScalingReady` condition
disappears from the service.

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

The deletion takes a few seconds, so the first try may still list the three
objects before the retry prints `none`.

## Cleanup

The order matters: the LLMInferenceService goes first, while KEDA is still
there to let go of its ScaledObject. Then the shared ConfigMap gets its key
removed and the controller is restarted so that it runs as before. WVA, the
proxy, KEDA and the monitoring stack are uninstalled; Helm does not delete the
CRD the WVA chart installed, so it is deleted by name.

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

The Kind cluster itself is shared by the tutorials in this environment; remove
it with the environment's `teardown.sh` when you are done.

## What we learned

- `spec.scaling` replaces `replicas`. From it the controller creates a
  VariantAutoscaling (the order to WVA) and a ScaledObject (the order to
  KEDA), and KEDA creates the HPA; removing `scaling` removes all three.
- WVA decides, KEDA and the HPA carry out. WVA reads the KV cache and the
  queue of every Pod from Prometheus and publishes `wva_desired_replicas`;
  the ScaledObject's trigger reads that metric with `threshold: 1`, so the
  HPA wants exactly that many Pods. Prometheus is in the middle twice, which
  is why WVA's ServiceMonitor label and the two Prometheus URLs (HTTPS for
  WVA, HTTP for KEDA) matter.
- A Pod is saturated above a KV cache or queue threshold, and WVA adds a
  replica when the average spare capacity falls below a trigger. The defaults
  (80% KV cache, 5 waiting) are for large models on GPUs; `facebook/opt-125m`
  with 1 GiB of KV cache reached 37% with 50 requests at once, so the
  thresholds were lowered to see anything.
- Up is quick, down is slow, and different parts set the times. Up: WVA's
  30-second analysis, KEDA's 15-second poll, then minutes for vLLM to start.
  Down: WVA changes nothing until the new Pod reports metrics, and then only
  when the load would still fit with one replica fewer; after that the HPA's
  300-second stabilization window passes before a Pod is removed.
