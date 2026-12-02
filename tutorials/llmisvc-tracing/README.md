# Where Does the Time Go? - Tracing a Request from the Gateway to the Model

<!-- tut:header -->

<!-- Generated from tutorial.yaml by `./tut sync` — do not edit by hand. -->
> **Status:** 🚧 draft · **Tested with KServe:** v0.20.0 · **Environment:** [`kind-kserve/v1`](../../envs/kind-kserve/v1/) · **GPU:** not required
>
> 🌐 [한국어](README.ko.md)

<!-- /tut -->

A request to an LLMInferenceService passes three programs before it is
answered: the Envoy proxy of the Gateway, the scheduler (EPP) that picks a
Pod, and vLLM. When an answer is slow, a metric says *that* it was slow. A
**trace** says *where*: every program on the way writes down what it did for
this one request and how long it took. Each of those records is a **span**;
the spans of one request, put together, are its trace. This tutorial stores
the spans of all three programs in Grafana Tempo, joins them into one trace,
and reads from it where a request spends its time.

> **Key question:** one request took 0.9 seconds. How much of that was the
> Gateway, how much the scheduler, and how much the model?

What you will learn:

- What a trace is made of: every program writes its own spans and sends them
  to one store by itself. Only a shared trace ID, carried from hop to hop in
  the HTTP header `traceparent`, makes them one trace.
- How the Gateway is told to trace: an EnvoyProxy object attached to one
  Gateway. The running proxy takes the setting without a restart.
- How to read the Gateway's spans, and why 16 of them say the same thing.
- What `spec.tracing` of an LLMInferenceService does: KServe passes tracing
  flags and variables to the scheduler and to vLLM, and both restart.
- Who joins whose trace: vLLM follows the Gateway, the scheduler follows only
  the caller. A caller that sends its own `traceparent` gets one trace of
  all three.
- Where the time goes: vLLM's span carries the time in the queue, the time
  to the first token and the time spent writing the answer.
- That vLLM also traces its own start, stage by stage: the place to look
  when a Pod is slow to become ready.

<a href="images/tracing-overview.svg" target="_blank"><img src="images/tracing-overview.svg" width="720" alt="A request with the header traceparent enters the Envoy proxy of the Gateway. The proxy asks the scheduler (EPP) which Pod to use and sends the request to vLLM with a traceparent header of its own. Each of the three programs sends its spans by itself to Grafana Tempo in the namespace tracing: the proxy because of an EnvoyProxy object attached to the Gateway, the scheduler and vLLM because of spec.tracing in the LLMInferenceService. Tempo puts spans with the same trace ID together; Grafana and kubectl read them from Tempo."></a>

Click the picture to open it at full size. The solid arrows are the request;
the dashed arrows are spans on their way to Tempo.

The scheduler is asked 16 times for one request in this setup. Step 3 says
why in a few lines ([llmisvc-request-flow](../llmisvc-request-flow/) shows
it in the configuration); here you will see those 16 calls as spans.

## Step 0: Environment

This prepares a Kind cluster with KServe LLMInferenceService and its gateway
stack (see the environment link above) and creates the namespace used below. It
is safe to run again.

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

## Step 1: Deploy the LLMInferenceService

Start from the service the other LLMInferenceService tutorials use: one vLLM
Pod on CPU that serves `facebook/opt-125m`. If you follow the
LLMInferenceService learning path in the UI, all its tutorials share one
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

```bash verify retry=30 delay=10
# On a second run the service still has the Pods of Step 4: wait until this
# manifest is in the Deployment and the Pods are replaced.
[ -z "$(kubectl get deployment demo-model-kserve -n "$NS" \
  -o jsonpath='{.spec.template.spec.containers[0].args}' | grep -e '--otlp-traces-endpoint' || true)" ]
kubectl rollout status deployment/demo-model-kserve-router-scheduler -n "$NS" --timeout=300s
kubectl rollout status deployment/demo-model-kserve -n "$NS" --timeout=900s
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=900s
```

Nothing in this manifest is about tracing, and nothing in the cluster
collects spans yet.

## Step 2: A place to keep traces

The programs on the way do not keep their spans. Each sends them to a
collector, in the OpenTelemetry protocol (OTLP). So the first thing a trace
needs is somewhere to go. [Grafana Tempo](https://grafana.com/oss/tempo/)
receives spans, stores them and puts the spans with the same trace ID
together. Install one Tempo Pod in its own namespace `tracing`, and a
Grafana next to it to look at traces in a browser (Step 9). Grafana is
exposed on NodePort 30093, so it can be reached from your machine.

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

Two ports of Tempo matter here. Spans come in on **4317** (OTLP over gRPC);
that is the address the Gateway, the scheduler and vLLM will be given.
Questions are answered on **3200** (HTTP): `/api/traces/<trace id>` returns
one trace, `/api/search` finds traces. Tempo has no address outside the
cluster, so the steps below reach port 3200 through the Kubernetes API
server (`kubectl get --raw` with the path of the Service). Keep that path in
a variable and ask Tempo whether it is up; Grafana is asked whether it can
reach Tempo.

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

Tempo keeps its traces in an `emptyDir` here: when the Pod goes, they are
gone. That is enough for a tutorial and nothing more.

## Step 3: Tell the Gateway to trace

The Envoy proxy of a Gateway can write spans, but it is not told to. In
Envoy Gateway the settings of a proxy are an **EnvoyProxy** object:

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

`provider` says where the spans go: the Service `tempo` in the namespace
`tracing`, port 4317. `samplingRate: 100` keeps every request. A trace costs
memory and network for every request, so a production Gateway keeps a few
percent; with 100 every request of this tutorial has a trace.

An EnvoyProxy does nothing until something refers to it. A Gateway refers to
one in its own namespace with `spec.infrastructure.parametersRef`; the
settings then hold for the proxy of that Gateway only. The Gateway here is
`kserve-ingress-gateway` in the namespace `kserve`. It is shared by every
LLMInferenceService of the cluster: from now on all of them are traced, and
the Cleanup takes the reference out again. Envoy Gateway runs the proxy
Pods of all Gateways in its own namespace, `envoy-gateway-system`, with the
Gateway's name in a label. Remember the name of this Gateway's proxy Pod
and when its containers started.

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

Now define what the next steps use again and again. `ask <trace id>` sends
one completion request (20 tokens, always the same prompt) and prints the
HTTP status and the seconds it took. `trace <trace id>` fetches a trace from
Tempo as JSON. `scripts/trace-tree.py` turns that JSON into something to
read; it only prints, you do not need to read it to follow the tutorial.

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
# How many path matches of the HTTPRoutes in this namespace lead to the scheduler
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

The last helper counts something in the service's HTTPRoute; the number,
16, comes back in every trace below, and this step explains it once the
first trace is on the screen. (On the learning path it is 17: the
AIGatewayRoute of the previous tutorial is still in the namespace and its
route adds one. Read 17 for 16, 19 for 18 and 54 for 51 from here on; the
checks work with the number they find.)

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

Look at the header `ask` sends. `traceparent` is the standard way (W3C Trace
Context) to hand a trace from one program to the next:

```text
traceparent: 00-<trace id, 32 hex digits>-<span id of the sender, 16 hex digits>-01
```

`00` is the version of the format, and the final `01` says "this trace is
being recorded, record your part too". A program that gets this header uses
the same trace ID for its own spans and names the sender's span as their
parent. Here the caller is `curl`, which writes no spans, so the span ID is
a made-up `00000000000000aa`. What the caller gains is that it knows the
trace ID before the request leaves, and can ask Tempo for exactly that
trace afterwards.

The last two digits are a decision, not a decoration. We sent the same
request with `00` there ("not recorded"): it was answered with 200, and
Tempo got no span for it from anyone, although the Gateway is set to keep
100%. `samplingRate` is the share the proxy keeps of the requests that
arrive without a decision; a caller that has decided is followed.

Envoy takes the new setting within a few seconds. Wait for it: this check
sends a request with a throwaway trace ID and asks Tempo for that trace,
again and again until the request is answered with 200 and its trace is
complete: 18 spans, 16 calls to the scheduler and two more.

```bash verify retry=24 delay=5
probe=$(new_trace_id)
ask "$probe" | grep '^HTTP 200 '
sleep 8   # the proxy sends its spans in batches
out=$(trace "$probe" | python3 scripts/trace-tree.py --count | tail -n 1); echo "$out"
[ "$out" = "$(printf '%3d' $((N + 2)))  spans in all" ]
```

Now send the request to look at, with a new trace ID, and count what Tempo
has under that ID. The proxy sends its spans in batches every few seconds,
so the check retries.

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

Your trace ID and time differ. (A first try may print fewer spans: the
proxy had not sent all of them yet.) The trace has 18 spans, all from one
sender:
`kserve-ingress-gateway.kserve` is the name the proxy gives itself, the
Gateway's name and namespace. It did not have to restart for this:

```bash verify
echo "proxy Pod before: $PROXY_POD"
echo "proxy Pod now:    $(proxy_pod)"
[ "$(proxy_pod)" = "$PROXY_POD" ]
```

The same Pod, and both of its containers have the start time they had
before: neither the Pod nor a container in it was replaced. Envoy Gateway
sends tracing to the running proxy as part of its listener configuration,
the same way it sends routes.

Print the trace as a tree: one line per span, with the time it started
(counted from the first span) and how long it took.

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

The numbers are from our run. Three kinds of span:

| Span | What the proxy did |
|------|--------------------|
| `ingress` | The whole request, from its arrival at the proxy to the last byte of the answer. Everything else hangs under it. |
| `ExternalProcessor.Process` | One call to the scheduler (EPP): "which Pod should this request go to?". Its full name is `async envoy.service.ext_proc.v3.ExternalProcessor.Process egress`, the gRPC method Envoy calls; the script shortens it. |
| `router` | The request to the Pod the scheduler chose, until the answer has come back. Its full name ends with the route rule that matched, `httproute/<namespace>/demo-model-kserve-route/rule/0`. |

**Why 16 calls to the scheduler.** The HTTPRoute KServe created for the
service does not have one rule for "everything". It lists the paths a
client may use (`/v1/completions`, `/v1/chat/completions` and others, each
under several prefixes), and 16 of these path matches send the request to
the scheduler. Envoy Gateway puts one scheduler filter into the proxy for
each of the 16, and a request passes all of them, whichever path it came
on. So the scheduler is asked 16 times, by 16 filters that ask the same
question about the same request.
([llmisvc-request-flow](../llmisvc-request-flow/) lists the matches and
the filters.) This comes from how the proxy configuration is built from
that route, not from anything you set. The trace shows it without reading
any configuration, 16 spans one after the other, and it also shows what it
costs, which is the next point. The number of matches counted in the route
and the number of scheduler spans in the trace are the same:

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

**Why they all take as long as the request.** A scheduler span does not end
when the scheduler has answered. Envoy keeps the call open as a stream until
the request is over, because the scheduler also looks at the answer on its
way back. So the length of these spans says nothing about how long the
scheduler needed. Their *start* does: Envoy waits for each answer before it
goes on to the next filter, so each span starts a little after the one
before (the first call took longest in every run we looked at, 1.3 ms
here), and the `router` span starts when the last answer is in. In our run
that was 6.0 ms after the request arrived. That is the whole cost of the
Gateway and 16 scheduler calls, less than 1% of this request. The other
99% is inside `router`: the time the Pod took.

The `router` span also says which Pod that was. Spans carry attributes;
print those of `router`:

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

`upstream_address` is the address the request was sent to. It is the vLLM
Pod:

```bash verify
pod_ip=$(kubectl get pods -n "$NS" -l app.kubernetes.io/component=llminferenceservice-workload \
  -o jsonpath='{.items[0].status.podIP}')
echo "vLLM Pod IP: $pod_ip"
trace "$T1" | python3 scripts/trace-tree.py --attrs router | grep "upstream_address = ${pod_ip}:8000" >/dev/null
```

So far the trace ends at the door of the Pod. What vLLM did with its 0.8
seconds is one bar with nothing inside.

## Step 4: Let the scheduler and vLLM trace too

The scheduler and vLLM can both write spans. An LLMInferenceService turns
that on with one field, `spec.tracing`. The second manifest is the first one
with that field:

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

What the field leaves out comes from a default. KServe keeps its defaults
for LLMInferenceServices in objects of the kind LLMInferenceServiceConfig
in the namespace `kserve`, and fills them in for every service. The one for
tracing is `kserve-config-llm-tracing`; according to KServe's source it is
used only for a service that has `spec.tracing`, and an empty
`tracing: {}` would take all four values from it:

```bash run
kubectl get llminferenceserviceconfig kserve-config-llm-tracing -n kserve \
  -o jsonpath='{.spec.tracing}{"\n"}'
```

```text
{"exporter":"otlp","exporterEndpoint":"http://otel-collector:4317","sampler":"parentbased_traceidratio","samplerArg":"0.05"}
```

Two of the defaults do not fit here, so the manifest sets them:

- `exporterEndpoint` is `otel-collector` in the service's own namespace.
  Nothing with that name exists here; the spans go to Tempo.
- `samplerArg` is `0.05`. The sampler `parentbased_traceidratio` reads
  "do what the sender decided; if nobody decided, keep this share of the
  traces". With 0.05 the scheduler would start a trace for one request in
  twenty. `"1"` keeps all of them. vLLM gets the same sampler, but for a
  request it never has to decide: the proxy has always decided before it
  (Step 5).

Apply it. The service is changed in place.

```bash run
kubectl apply -f manifests/llmisvc-cpu-tracing.yaml -n "$NS"
```

KServe does not trace anything itself. It rewrites the two Deployments of
the service so that their programs do. Wait until both have the new
settings, then look at them:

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

- The **scheduler** gets the flag `--tracing=true` and the standard
  OpenTelemetry variables: where to send (`OTEL_EXPORTER_OTLP_ENDPOINT`),
  how (`otlp`), and the sampler. Its spans will carry the name
  `inference-scheduler`.
- **vLLM** gets its own two flags: `--otlp-traces-endpoint` with the same
  address, and `--collect-detailed-traces all`, which makes it measure the
  stages inside the model as well (Step 6). It gets the same variables; its
  spans carry the name `inference-server-decode`.

The names are fixed by KServe; both containers also get
`OTEL_RESOURCE_ATTRIBUTES` with the namespace and the name of the service.
The `-decode` in vLLM's name is not the decode time of Step 6. It is
KServe's name for the role of this Pod: its source has a second name,
`inference-server-prefill`, for services that split reading the prompt and
writing the answer over two kinds of Pods. A service like this one has
only the first kind.

A changed Pod template means new Pods, and the two Deployments replace
theirs differently. The scheduler's Deployment has the strategy `Recreate`:
the old Pod is stopped before the new one starts. Until the new one
answers there is no scheduler, the service is not `Ready`, and every
request gets 500. We measured it with one request a second: 500 from 3
seconds after the `kubectl apply` until 47 seconds after it, both when
turning tracing on and when turning it off. The vLLM Deployment does a
rolling update: the old Pod answers until the new one has loaded the model,
one to two minutes on CPU. So turning tracing on or off interrupts a
running service for most of a minute.

```bash verify retry=6 delay=10
kubectl rollout status deployment/demo-model-kserve-router-scheduler -n "$NS" --timeout=300s
kubectl rollout status deployment/demo-model-kserve -n "$NS" --timeout=900s
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=300s
ask | grep '^HTTP 200 '
```

The last line sends a request without a trace ID and insists on 200,
so the next step starts after the interruption.

## Step 5: One request, one trace, three senders

Send the same request as in Step 3, with a new trace ID, and count what
Tempo has under that ID. The scheduler and vLLM also send their spans in
batches, so the check retries.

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

The same 18 spans of the proxy, and 33 new ones:

- `gateway.request`, 16 times: the scheduler's side of each of the 16
  calls. Like Envoy's side it stays open until the request is over.
- `gateway.request_orchestration`, 16 times: the part of a call in which
  the scheduler decides: it reads the model name, scores the Pods and picks
  one. In our run the first took 2.3 ms and each of the others 0.2 ms or
  less.
- `llm_request`, once: the request inside vLLM.

Three programs sent these spans, each on its own connection to Tempo, none
knowing of the others. Tempo put them together because they carry the same
trace ID. Who gave it to whom? The tree shows which span hangs under which:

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

Read each line as "child <- parent".

- `ingress` hangs under `00000000000000aa`, "not in this trace". That is
  the made-up span of the caller: `curl` named it in `traceparent` and never
  sent a span with that ID to Tempo.
- `llm_request` hangs under `router`. When Envoy sends the request on to the
  Pod it replaces `traceparent` with one of its own: the same trace ID, and
  the `router` span as the sender. vLLM reads it and continues from there.
- `gateway.request` does **not** hang under `ExternalProcessor.Process`,
  although those two are the two ends of the same call. It hangs under the
  caller's span, next to `ingress`. With every call Envoy hands the
  scheduler the HTTP headers of the request, and the scheduler takes its
  parent from the `traceparent` among them (so the source of the scheduler
  says; the output above agrees). At that point the header is still the
  caller's: Envoy writes its own `traceparent` only when it sends the
  request on to the Pod. So nothing in the trace says which
  `gateway.request` belongs to which `ExternalProcessor.Process`; the start
  times, one pair after the other, are the only hint.

```bash verify
p=$(trace "$T2" | python3 scripts/trace-tree.py --parents)
echo "$p" | grep '^  1  llm_request \[inference-server-decode\]  <-  router ' >/dev/null
echo "$p" | grep "^$(printf '%3d' "$N")  gateway.request \[inference-scheduler\]  <-  span 00000000000000aa, not in this trace$" >/dev/null
echo "$p" | grep '^  1  ingress \[kserve-ingress-gateway.kserve\]  <-  span 00000000000000aa, not in this trace$' >/dev/null
```

So the scheduler's spans are in this trace only because the caller sent a
trace ID. Step 7 shows what happens when it does not.

## Step 6: Where the time goes

Print the whole tree of the new trace.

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

A line that is not indented is a span whose parent is not in the trace:
`ingress` and the 16 `gateway.request` spans, side by side under the
caller's span (Step 5).

This request took 925 ms, the one of Step 3 took 835 ms. That is not the
price of tracing: the same request took between 0.83 and 0.93 seconds from
run to run on this machine, with tracing in the Pods or without (the one of
Step 7, traced as well, took 0.84).

Follow the start times down the page. The first round is the slow one: the
proxy opens the call at 0.1 ms, the scheduler has it at 6.4 ms and needs
2.3 ms to decide, and the proxy opens the next call at 9.3 ms. This was the
first request to a scheduler Pod that had just started. From the second
round on, a round takes about 0.3 ms, and the decision is 0.2 ms of it or
less; the rest is the way there and back. After 16 rounds, at 14.4 ms, the
request leaves for the Pod, and vLLM has it at 15.9 ms. (The three programs
run on one machine here, so their clocks agree. Across machines, a few
milliseconds of clock difference can make a span seem to start before its
parent.)

That leaves the 904 ms inside vLLM. The span `llm_request` explains them
in its attributes:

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

The times are in seconds. Three of them follow one another: the request
waits, the model reads the prompt, the model writes the answer.

| Attribute | Meaning | Our run |
|-----------|---------|---------|
| `time_in_queue` | waiting inside vLLM until the engine takes the request | 0.3 ms |
| `time_in_model_prefill` | the model reads the prompt (6 tokens) | 16 ms |
| `time_in_model_decode` | the model writes the answer, token by token | 875 ms |

The other three are sums or overlap with those:

| Attribute | Meaning | Our run |
|-----------|---------|---------|
| `time_in_model_inference` | prefill and decode together | 891 ms |
| `e2e` | the whole request inside vLLM, from its arrival to the last token | 904 ms |
| `time_to_first_token` | from the arrival to the first token of the answer | 28 ms |

`e2e` is 12 ms more than the time in the model. That is vLLM outside the
model: reading the HTTP request, turning the prompt into tokens, sending the
answer. Most of it lies before the first token: 28 ms to the first token,
of which queue and prefill explain 16.

That answers the key question for this request:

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

The request was not slow because of the Gateway or the scheduler, and it
did not wait in a queue. It spent its time writing tokens, about 44 ms for
each on this CPU. This run had no queue, so it cannot show one; but the
attribute is where it would appear. A request that waits because the Pod is
busy with others has a `time_in_queue` that is a large part of its `e2e`,
and more replicas help it. A request whose time is in decode, like this
one, gains nothing from more replicas; fewer `max_tokens` or faster
hardware shorten it.

The attributes are there because of `--collect-detailed-traces all`; check
that the two that split the time are present and that the token count is
the one asked for:

```bash verify
a=$(trace "$T2" | python3 scripts/trace-tree.py --attrs llm_request)
echo "$a" | grep 'gen_ai.latency.time_in_queue = ' >/dev/null
echo "$a" | grep 'gen_ai.latency.time_in_model_decode = ' >/dev/null
echo "$a" | grep 'gen_ai.usage.completion_tokens = 20$' >/dev/null
```

## Step 7: A caller that sends no trace ID

Most callers send no `traceparent`. Call `ask` without a trace ID; it then
leaves the header out. Without an ID to ask for, search Tempo for the traces
that began after this moment: `found` prints the ID of each, the sender of
its first span and that span's name.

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

Tempo needs a few seconds until a new trace shows up in a search, so the
first tries of this check may print nothing.

```bash verify retry=12 delay=5
out=$(found); echo "$out"
echo "$out" | grep ' kserve-ingress-gateway.kserve ingress$' >/dev/null
echo "$out" | grep ' inference-scheduler gateway.request$' >/dev/null
```

```text
92ab1da973fa0e8a1954932cbfcee472 inference-scheduler gateway.request
840692789a4aee956ea76e1b6401ce1b kserve-ingress-gateway.kserve ingress
```

One request, **two traces**: one that begins at the scheduler, one that
begins at the proxy. Keep the two IDs and look into each: the spans of the
proxy's trace, and what hangs under what in the scheduler's.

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

- The **proxy** got no trace ID, so it made one up. Its trace has its 18
  spans and `llm_request`.
- The **scheduler** found no `traceparent` among the request's headers on
  the first of the 16 calls. So it started a trace of its own (this is
  where `samplerArg` decides: with KServe's default of 0.05 it would do so
  for one request in twenty). It also wrote the `traceparent` of that trace
  into the request's headers. The other 15 calls found it there and hang
  under the first.
- **vLLM** is in the proxy's trace, not in the scheduler's, although the
  request now carried the scheduler's `traceparent`. The proxy has the last
  word: when it sends the request to the Pod it replaces the header with
  its own, as in Step 5.

Both traces are true, and neither tells the whole story: the proxy's has no
scheduler in it, the scheduler's nothing else. Nothing in the two traces
links one to the other; with these settings we found no way to make the
scheduler follow the proxy's trace. Whoever is first on the way of a
request and can write spans should therefore start the trace: an
application that calls the model sends `traceparent`, and gets one trace as
in Step 5, with its own spans on top.

## Step 8: The trace nobody asked for

vLLM also traces something that is not a request: its own start. Search for
the span name `Overall Loading`. The search language of Tempo (TraceQL)
puts conditions in braces; the query must be URL-encoded to travel in a
path.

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

This is the Pod that started in Step 4, and the trace says why a vLLM Pod
needs most of a minute before it is ready, even with the model already
downloaded. In our run, of 45 seconds: 10.6 passed before the engine
process began its work (`EngineCoreProc init` starts that late), 0.7 went
into `Executor init`, which includes loading the weights of this small
model, and 33.5 into `Prepare model`, the last stage before vLLM takes
requests. For a Pod that is slow to start, this
trace is the place to look first. It names the stages, not what happens in
them: `--depth 3` hides only a few short spans further down (0.2 s for the
KV cache under `Prepare model`), so the 33.5 seconds are one bar here too.
We did not test whether this trace is also subject to `samplerArg`.

## Step 9: Look at a trace in Grafana

Everything above read Tempo with `kubectl`. A trace is easier to take in as
a picture: one bar per span on a time axis. Grafana draws that, and Step 2
installed one with Tempo as its data source, on NodePort 30093 of the
cluster's nodes. Print the address of the trace of Step 5 in it:

```bash run
GRAFANA_URL="http://$(echo "$LLM_URL" | sed 's|^http://\([^:/]*\).*|\1|'):30093"
echo "open: ${GRAFANA_URL}/explore?left=%7B%22datasource%22:%22tempo%22,%22queries%22:%5B%7B%22query%22:%22${T2}%22,%22queryType%22:%22traceql%22%7D%5D%7D"
```

Open the printed address in a browser. It is **Explore** with the data
source **Tempo** and the trace ID of Step 5 as the query. (By hand:
Explore, query type TraceQL, paste a trace ID, Run query.) No login is
asked for: this Grafana lets everyone in as administrator, which is only
acceptable on a laptop.

<a href="images/grafana-trace.png" target="_blank"><img src="images/grafana-trace.png" width="720" alt="Grafana's trace view of the trace of Step 5. The header says kserve-ingress-gateway.kserve: ingress, the trace ID, duration 925.38 ms, Services 3 and 51 spans. Below it one row per span with a bar on a time axis: ingress on top, 16 rows async envoy.service.ext_proc.v3.ExternalProcessor.Process whose orange bars all run to the right end, then router with llm_request of inference-server-decode under it as a dark bar, then the rows of inference-scheduler in violet: gateway.request with a long bar, each followed by gateway.request_orchestration with a bar too short to see and its time in microseconds."></a>

What the page shows, from the top:

- The header: the sender and name of the first span, the trace ID, the
  duration (925.38 ms in the picture), "Services 3" for the three senders,
  and "51 spans".
- One row per span, with the sender's name in bold where a new sender
  begins, and a bar that says when the span started and how long it lasted.
  Each sender has its own colour. Grafana orders the rows by parent, not by
  time: first `ingress` with everything under it, then the spans of the
  scheduler, which hang under the caller's span (Step 5).
- The 16 calls to the scheduler are the block of orange bars that all end
  together at the right, as Step 3 explained. Their left ends are a few
  pixels apart: that is the 14 ms.
- `router` is the last orange row, and `llm_request` under it is the dark
  bar. Click that row and open **Span attributes** to see the
  `gen_ai.latency.*` values of Step 6.
- Below, in violet, the scheduler: a long `gateway.request` bar for each
  call, and under each a `gateway.request_orchestration` too short to draw,
  with its time next to it (2.3 ms for the first, then 30 to 110
  microseconds in the rows of the picture).

Grafana gets the trace from Tempo when the page opens. The check asks
Grafana for the same trace the way the page does, through its data source,
and counts the spans:

```bash verify retry=6 delay=5
out=$(curl -s "${GRAFANA_URL}/api/datasources/proxy/uid/tempo/api/traces/${T2}" \
  | python3 scripts/trace-tree.py --count | tail -n 1); echo "$out"
[ "$out" = "$(printf '%3d' $((3 * N + 3)))  spans in all" ]
```

```text
 51  spans in all
```

## Cleanup

Take the reference out of the shared Gateway first, so that its proxy stops
tracing before Tempo goes; then delete the EnvoyProxy, the service and its
namespace, and the namespace `tracing` with Tempo and Grafana. The proxy
is not restarted by this either.

```bash cleanup
kubectl patch gateway kserve-ingress-gateway -n kserve --type merge \
  -p '{"spec":{"infrastructure":{"parametersRef":null}}}'
kubectl delete -f manifests/envoy-tracing.yaml --ignore-not-found
kubectl delete llminferenceservice demo-model -n "$NS" --ignore-not-found --wait=true
kubectl delete namespace "$NS" --ignore-not-found
kubectl delete -f manifests/grafana.yaml -f manifests/tempo.yaml --ignore-not-found
```

The Kind cluster itself is shared by the tutorials in this environment; remove
it with the environment's `teardown.sh` when you are done.

## What we learned

- A trace is not collected in one place. The proxy, the scheduler and vLLM
  each write their own spans and send them to Tempo; only the trace ID in
  the header `traceparent` makes them one trace.
- The Gateway traces when an EnvoyProxy object with `telemetry.tracing` is
  attached to it with `spec.infrastructure.parametersRef`. The running
  proxy takes it without a restart. Its trace has 18 spans here: `ingress`,
  `router`, and 16 calls to the scheduler.
- The 16 scheduler spans last as long as the request because the call
  stays open; what the scheduler costs is how late `router` starts: 6 ms
  for the proxy and all 16 calls in our run, 14 ms right after the
  scheduler had restarted.
- `spec.tracing` makes KServe pass `--tracing=true` to the scheduler,
  `--otlp-traces-endpoint` and `--collect-detailed-traces all` to vLLM, and
  the `OTEL_*` variables to both; both get new Pods. The default endpoint
  and the default share of 0.05 come from `kserve-config-llm-tracing`.
- vLLM continues the trace of the proxy. The scheduler continues only a
  trace the caller started; without `traceparent` from the caller, one
  request leaves two traces.
- vLLM also traces its start (`Overall Loading`): of 45 seconds here,
  33.5 were the stage `Prepare model`, not the loading of the weights.
- Of 925 ms, 2% was the Gateway with the scheduler and 95% was vLLM
  writing 20 tokens. The attributes of `llm_request` split the time inside
  vLLM into queue, prompt and answer, which is what tells "add replicas"
  from "the model is this slow".
