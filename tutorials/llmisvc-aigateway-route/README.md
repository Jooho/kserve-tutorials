# Count Tokens, Not Only Requests - Token Limits with AIGatewayRoute

<!-- tut:header -->

<!-- Generated from tutorial.yaml by `./tut sync` — do not edit by hand. -->
> **Status:** 🚧 draft · **Tested with KServe:** v0.20.0 · **Environment:** [`kind-kserve/v1`](../../envs/kind-kserve/v1/) · **GPU:** not required
>
> 🌐 [한국어](README.ko.md)

<!-- /tut -->

A request limit treats every call to a model the same: one request, one unit.
For an LLM that is a poor measure. A two-word prompt and a prompt of several
pages are both one request, yet the second keeps the model busy far longer.
Services that sell LLM access therefore limit two things: requests a minute
and **tokens** a minute. To limit tokens, something at the Gateway has to
know how many tokens each answer used. A plain HTTPRoute cannot know that.
A route of the Envoy AI Gateway, an **AIGatewayRoute**, can: it makes the
Gateway read every answer as an LLM answer. This tutorial gives an
LLMInferenceService such a route and then limits each tier (gold, silver,
bronze) by both measures.

> **Key question:** how do you give the bronze tier 10 requests *and* 300
> tokens a minute, when only the model knows how many tokens an answer used?

What you will learn:

- Why a request limit is not enough for an LLM: two requests that count the
  same can differ in cost by more than ten times.
- Who counts the tokens: an AIGatewayRoute adds a sidecar to the Gateway's
  Envoy proxy that reads the `usage` field of every answer. The model and
  the scheduler (EPP) are not changed.
- How an LLMInferenceService uses a route it did not create: it refers to
  the route instead of asking KServe for one, its URL changes, and policies
  attached to the old route do not move to the new one.
- How a token budget is charged: after the answer, with the number the
  sidecar wrote down. The request that crosses the line still gets its
  answer; the next one is refused.
- How two budgets work together: a request must fit both, and the answer
  tells the caller which one refused it.

<a href="images/token-limit-overview.svg" target="_blank"><img src="images/token-limit-overview.svg" width="720" alt="A request with an x-api-key header enters the Envoy proxy of the Gateway. The API key check sets the header x-user-tier. The rate limit check asks the rate limit service whether the tier has requests and tokens left in this minute, and answers 429 if not. The request goes through the InferencePool and the scheduler to a vLLM Pod. On the way back, the sidecar ai-gateway-extproc, which the AIGatewayRoute added to the proxy Pod, reads usage.total_tokens from the answer; the proxy reports that number to the rate limit service, which adds it to the tier's token counter in Redis."></a>

Click the picture to open it at full size. The upper row is the way of a
request to the model; the lower row is what happens with the answer, and that
is the new part.

This tutorial uses API keys and a global rate limit the way
[llmisvc-traffic-control](../llmisvc-traffic-control/) explains them step by
step. It sets both up again here, briefly, so that it runs on its own.

## Step 0: Environment

This prepares a Kind cluster with KServe LLMInferenceService and its gateway
stack (see the environment link above) and creates the namespace used below. It
is safe to run again.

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

```bash verify
kubectl wait --for=condition=Ready llminferenceservice/demo-model -n "$NS" --timeout=900s
```

Look at the `router` part of the manifest: `route: {}` asks KServe to create
an HTTPRoute for the service, and `gateway: {}` says "on the Gateway KServe
uses by default". Step 5 changes exactly these two lines.

## Step 2: One request is not one cost

`gateway-url.sh` prints the URL of the service on the shared Gateway (the
worker node's address, the Gateway's NodePort, then `/<namespace>/<name>`).
Keep the part before the path as well; it is needed from Step 4 on.

```bash run
GATEWAY_URL=$("$TUT_LIB/llmisvc/v1/gateway-url.sh" "$NS" demo-model)
GATEWAY_ROOT=${GATEWAY_URL%/"$NS"/demo-model}
LLM_URL=$GATEWAY_URL
echo "service: $GATEWAY_URL"
echo "gateway: $GATEWAY_ROOT"
```

The steps below send the same two prompts again and again, so define them
once, with a helper. `ask <api-key> <prompt>` sends a completion request to
`$LLM_URL` and prints one line: the HTTP status, the tokens the answer
reports in `usage.total_tokens`, and the headers `x-ratelimit-limit` and
`x-ratelimit-remaining` if they are there. `max_tokens` is 1, so the model
writes a single token and the cost of a request is the length of its prompt
plus one.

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

Send each prompt once. The requests carry the gold API key. No policy looks
at it yet, so it changes nothing here. (On the learning path the namespace
still has the API key check of the previous tutorial, and there the key is
what lets these two requests in, and its request limit adds an
`x-ratelimit` header to the two lines.) The route can need a moment after the
service turns `Ready`, so the check retries. (The same when you run Step 1
again after Step 5: the service goes back to a route of its own, and for
some seconds we saw 500 here while the routes changed.)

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

Both are one request. The short one cost 3 tokens: 2 for the prompt (the
model's tokenizer puts a start-of-text token before `Hi`) and 1 for the
answer. The long one cost 52: the start token, five sentences of 10 tokens,
and 1 for the answer. That is seventeen times as much. A limit of "10 requests a minute" lets a caller spend 30
tokens or 520, or far more with longer prompts and answers. The number that
says what a request really cost is in the answer's body, in
`usage.total_tokens`, and so far nobody at the Gateway reads it.

## Step 3: API keys and a rate limit service

Two things from [llmisvc-traffic-control](../llmisvc-traffic-control/) are
needed before the new part. In short:

- **Tiers come from API keys.** Three Secrets hold one key each; the name an
  entry is stored under (`gold`, `silver`, `bronze`) is the *client ID* that
  Envoy Gateway reports for a caller with that key.
- **A global rate limit needs a counting service.** Envoy Gateway starts a
  rate limit service (`envoy-ratelimit`) when it is told where to keep the
  counters: a Redis. A budget of "N a minute" is a counter per clock minute.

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

The Redis and the Envoy Gateway setting are a shared step
(`envoy-rate-limit-backend`), copied from that tutorial as it is. The manifest
it applies:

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

Install a small Redis in its own namespace. It keeps nothing on disk; if it
restarts, the counters start at zero.

```bash run
kubectl apply -f manifests/redis.yaml
kubectl rollout status deployment redis -n redis-system --timeout=180s
```


Then tell Envoy Gateway about it. Its configuration is part of the Helm
release `eg` that the environment installed, so the change is a `helm upgrade`
of that release with the same chart version and its present values
(`--reuse-values`), plus the two new ones. This is cluster-wide state: every
Gateway of this Envoy Gateway can use the rate limit service from now on. The
cleanup takes the setting out again.

```bash run
EG_VERSION=$(helm list -n envoy-gateway-system --filter '^eg$' -o json \
  | python3 -c 'import json, sys; print(json.load(sys.stdin)[0]["chart"].rsplit("-", 1)[1])')
echo "Envoy Gateway chart version: $EG_VERSION"
helm upgrade eg oci://docker.io/envoyproxy/gateway-helm --version "$EG_VERSION" \
  -n envoy-gateway-system --reuse-values \
  --set config.envoyGateway.rateLimit.backend.type=Redis \
  --set config.envoyGateway.rateLimit.backend.redis.url="redis.redis-system.svc.cluster.local:6379"
```

Helm prints the chart's install notes again ("PLEASE BE PATIENT: Envoy
Gateway may take a few minutes to install"). Nothing is installed again; the
line that matters is `Release "eg" has been upgraded`.

The upgrade changes one ConfigMap. Envoy Gateway notices the changed file
without restarting, and then creates a new Deployment, `envoy-ratelimit`. That
took between half a minute and a little over a minute in our runs, most of it
the time the kubelet needs to bring the changed ConfigMap into the Pod. Until
then the check prints `deployments.apps "envoy-ratelimit" not found` and tries
again; that is expected.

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

Nothing checks a key or counts anything yet. The policies that do come in
Steps 6 and 7, and they attach to a route that does not exist yet.

## Step 4: Create an AIGatewayRoute

The environment installed the Envoy AI Gateway next to Envoy Gateway: a
controller that adds LLM features to Gateways of Envoy Gateway. Its
AIGatewayRoute is a route like an HTTPRoute, with one difference that
matters here: the proxy treats what passes through it as LLM calls.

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

Three things to read in it:

- `parentRefs` is the Gateway KServe uses, `kserve/kserve-ingress-gateway`.
  The route attaches to the same Gateway the service is on now.
- The `backendRefs` entry is the InferencePool KServe created for the service
  (`<name>-inference-pool`). An InferencePool is the group of the service's
  vLLM Pods together with its scheduler (the endpoint picker, EPP); a route
  that sends a request to the pool lets that scheduler pick the Pod. So the
  scheduler works as before; only the way into the pool changes.
- `llmRequestCosts` names what to write down for every answered request:
  input tokens, output tokens and their sum. Step 7 uses the sum.

First look at the Gateway's proxy Pod as it is now:

```bash run
kubectl get pods -n envoy-gateway-system \
  -l gateway.envoyproxy.io/owning-gateway-name=kserve-ingress-gateway \
  -o jsonpath='{range .items[*]}{.metadata.name}{":  "}{.spec.initContainers[*].name}{" "}{.spec.containers[*].name}{"\n"}{end}'
```

```text
envoy-kserve-kserve-ingress-gateway-deaaa49b-6f676c47b8-96zpf:   envoy shutdown-manager
```

Two containers: Envoy itself and a helper for a clean shutdown. Now create
the route.

```bash run
kubectl apply -n "$NS" -f manifests/aigateway-route.yaml
```

The AI Gateway controller reacts in two ways. It creates an HTTPRoute of the
same name, which is what Envoy Gateway really programs. And because this is
the first AIGatewayRoute on the Gateway, it restarts the Gateway's proxy
Deployment with one more container, `ai-gateway-extproc` (Envoy AI Gateway
source, `internal/controller/gateway_mutator.go`). The restart is a rolling
one, about half a minute in our runs: the new Pod starts, then the old one
goes. This is a change to the shared Gateway, not only to this namespace;
every route on it now runs through a proxy Pod with that sidecar. The check
waits until the route is accepted and every proxy Pod has the sidecar.
While it waits it prints both Pods, the old one still without the sidecar,
and tries again; the last output has only the new Pod.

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

`ai-gateway-extproc` is an *external processor*: Envoy hands it each request
and each answer of an AI route before it sends them on. That is how it can
read the `usage` field of an answer. It runs as a sidecar (an init container
that keeps running), so it is listed first.

Now the HTTPRoute the controller wrote:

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

The service now has two routes on the same Gateway. KServe's
`demo-model-kserve-route` still serves `/<namespace>/<name>/...`. The new one
takes `/`: every path of the Gateway that no more specific route claims. Its
first rule sends the request to the InferencePool. The second is a fallback
the controller always adds, for requests the matches of the rules above it
do not take; our one rule has no matches and takes everything, so the
fallback has nothing to do here. Because the route matches `/` without a
host name, one Gateway has room for one such catch-all route. With several
models on a Gateway an AIGatewayRoute needs `hostnames` or stricter matches;
this tutorial has one model and does not go into that.

So the model has a second door, at the root of the Gateway. Point the helper
at it and ask, this time without a key:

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

The same model answers at `<gateway>/v1/completions`, with no prefix and no
key. Remember this for Step 6: a policy belongs to one route. Whatever
protected the first door does not protect the second. (If you come back to
this step after Step 6, the answer is 401, and the check passes on that.)

## Step 5: Give the service the new route

The LLMInferenceService still owns its first route. Tell it to use the new
one instead. The second manifest is the first one with a different `router`
part:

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

`route.http.refs` names an HTTPRoute somebody else manages, here the one the
AIGatewayRoute created. The second change is not optional. With its own
route but `gateway: {}`, the service is refused by KServe's admission
webhook; the check sends that variant as a dry run to show the answer:

```bash verify
out=$(sed '/^    gateway:$/,/^          namespace: kserve$/c\    gateway: {}' manifests/llmisvc-cpu-ai-route.yaml \
  | kubectl apply --dry-run=server -n "$NS" -f - 2>&1 || true)
echo "$out"
echo "$out" | grep "cannot be used with a managed gateway" >/dev/null
```

```text
The LLMInferenceService "demo-model" is invalid: spec.router.route.http.refs: Invalid value: [{"name":"demo-model-ai-route"}]: unsupported configuration: custom HTTP routes ('spec.router.route.http.refs') cannot be used with a managed gateway ('spec.router.gateway'); either remove 'spec.router.route.http.refs' or set 'spec.router.gateway.refs'
```

Leaving `route` out altogether is not the way either. KServe then creates no
route, but it also finds no Gateway for the service through a route of its
own, and the service does not become `Ready` (KServe source,
`pkg/controller/v1alpha2/llmisvc/router_discovery.go`). Referring to the
route keeps the service and its status complete.

Apply the manifest with both changes:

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

Three things follow, and the check looks at each: the service stays `Ready`,
KServe deletes the route it had created, and the URL in the service's status
becomes the root of the Gateway.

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

Nothing behind the Gateway restarted for this. The vLLM Pod and the
scheduler Pod are the ones from Step 1; compare their start times with the
creation time of the AIGatewayRoute:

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

The first door is closed now. The old URL, with the `/<namespace>/<name>`
prefix, no longer belongs to any route of its own, so the request falls to
the catch-all route. There the sidecar sees it first: it looks at every
request of the route on the way in as well, and it only knows the paths of
the OpenAI API, such as `/v1/completions` directly under the root. For any
other path it answers 404 itself:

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

Callers of this service have to move to the new URL when you make this
change; plan for that. (The request carries a valid key, so the answer stays
404 after Step 6 as well.)

About the two addresses you have seen: `status.url` is the address of the
Gateway's LoadBalancer Service, and `$GATEWAY_ROOT` is a node's address with
the NodePort of the same Service. Both lead to the same proxy. The tutorial
uses the second because it is reachable on every machine that runs Kind. The
change that matters to a caller is the path: `/v1/completions` directly
under the root, without `/<namespace>/<name>`.

## Step 6: The key check does not move by itself

Step 4 showed the new route answering without a key. That is still so, and
now it is the only way to the model. Attach the API key check to the route
by its name:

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

The proxy now looks for the header `x-api-key` on every request of the
route, answers 401 when the key is in none of the three Secrets, and
otherwise sets the header `x-user-tier` to the client ID of the key. A
policy reaches the proxy a moment after it is accepted, so the check
retries.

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

A refused request has no `usage`, so `tokens=` is empty: the proxy answered
it and the model never saw it.

## Step 7: Two budgets for each tier

Now the limits. One BackendTrafficPolicy holds six rules, two for each tier:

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

| Tier | Requests a minute | Tokens a minute |
|---|---|---|
| gold | 100 | 5000 |
| silver | 30 | 1000 |
| bronze | 10 | 300 |

The first three rules are plain request limits. The last three look almost
the same; the field is still called `requests`, but the `cost` block changes
what is counted:

- `cost.request` is what a request takes from the budget when it arrives:
  the number 0. Nobody knows yet how many tokens the answer will use, so
  nothing is charged; the proxy only asks whether the budget still has
  anything left.
- `cost.response` is what it takes when the answer has gone out: the value
  the sidecar stored under `llm_total_token`, the name from
  `llmRequestCosts` in Step 4. `io.envoy.ai_gateway` is the place in Envoy's
  per-request metadata where the sidecar writes.

This is why the route had to change. On KServe's own HTTPRoute there is no
sidecar in the path, nothing writes that metadata, and a rule like this
would never charge anything.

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

The answer to a gold request now names both budgets of its tier:
`100;w=60` is 100 in a window of 60 seconds, `5000;w=60` is 5000 in the same
window. The header does not say which is requests and which is tokens; you
know it from the policy. The first number, before the list, is the limit of
the budget that has the fewest units left for this caller, requests and
tokens compared as plain numbers. `x-ratelimit-remaining` is what that
budget has left: here 99, the 100 requests less this one, because 99
requests are fewer than the 4997 tokens that remain. (A third header,
`x-ratelimit-reset`, gives the seconds until that budget's minute ends.)

`type: Global` in the policy means the counters are kept by the rate limit
service for all proxy Pods together, not by each proxy for itself. And the
cost need not be the sum: with `llm_output_token` or `llm_input_token` as
the key, a rule would charge only what the model wrote or only what it read.

## Step 8: Run out of tokens before running out of requests

The bronze tier has 10 requests and 300 tokens a minute. The long prompt
costs 52 tokens, so six of them are 312. Send eight long requests with the
bronze key:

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

Read it line by line:

- Requests 1 to 5 use 260 tokens. Each arrives while something is left and
  is charged 52 when its answer has gone out.
- Request 6 arrives with 40 tokens left. That is less than it will use, but
  nobody can know that before the model has answered. It is let in, gets
  its answer, and is charged 52: the counter stands at 312, over the budget.
  Sent one after the other, requests overrun a token budget by a part of
  the last one. Requests sent at the same time are all let in while
  something is left, so together they can overrun it by more; that follows
  from charging after the answer, and this tutorial does not measure it.
- Request 7 finds nothing left and gets 429, although it is only the
  seventh request of ten. The first number of `x-ratelimit-limit` turned
  from 10 to 300 and `x-ratelimit-remaining` is 0: the budget with the
  fewest units left is now the 300 one, and it is empty.
- Up to request 6 the headers showed only the request budget (9, 8, ... 4
  left), because the tokens left were always the larger number: 40 against 4
  at request 6. A caller does not see its token budget in these headers
  until it is nearly gone. To know its balance earlier it adds up the
  `usage.total_tokens` of its answers.

The requests here are plain ones, answered in one piece. Streamed answers
are not covered in this tutorial.

A window is a clock minute. If your eight requests start just before one
ends, the count starts again in the middle and the picture differs; and if
bronze has already used its requests or tokens in this minute, every line is
a 429. Wait for the next minute and run the block again. The check does the
same by itself: it sends long requests until one is refused, expects that
within eight, and expects the refusal to name the 300 budget; if not, it
tries again 20 seconds later.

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

Right after the loop above the first request of the check is refused at
once, hence `request 1`; in a fresh minute it would be request 7.

The counters are in Redis, one key per rule and minute. Print the ones of
this route with their values (the value first, then the end of the key: the
rule number and the second the minute began):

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

The rules are numbered from 0 in the order of the policy. Rule 2 is bronze
requests: 9, the eight of the loop and one of the check, because a refused
request is counted too (a caller that keeps retrying drives this counter far
past 10 and stays refused until the minute ends; a request stopped by the
key check with 401 is not counted, it never gets this far). Rule 5 is bronze
tokens: 312, the sum of
`usage.total_tokens` of the six answers, to the token. Rules 0 and 3 are the
gold request of Step 7: one request, 3 tokens. (You see more lines when the
minute changed in between; the number after `_` is the second a minute
began.) The rate limit
service never looked into an answer; the proxy reported the number the
sidecar gave it. The check finds a bronze token counter at or over 300:

```bash verify retry=5 delay=20
for i in 1 2 3 4 5 6 7 8; do
  ask demo-bronze-key-11111 "$LONG" | grep '^HTTP/1.1 429' >/dev/null && break
done
vals=$(kubectl exec -n redis-system deploy/redis -- sh -c \
  'for k in $(redis-cli --scan --pattern "*demo-model-ai-route*rule-5-match-0_*"); do redis-cli get "$k"; done')
echo "bronze token counters: $(echo $vals)"
echo "$vals" | grep -E '^(3[0-9][0-9]|[4-9][0-9][0-9])$' >/dev/null
```

The other tiers have their own counters. While bronze is refused, a gold
request passes, even with the long prompt:

```bash verify
out=$(ask demo-gold-key-12345 "$LONG"); echo "$out"
echo "$out" | grep '^HTTP/1.1 200 OK  tokens=52 ' >/dev/null
```

## Step 9: Run out of requests before running out of tokens

With short prompts it is the other budget that ends first: ten requests of 3
tokens are 30 tokens, a tenth of the token budget. Wait for a new minute
first. The check asks with the short prompt until bronze is let in again (at
most a minute):

```bash verify retry=8 delay=10
out=$(ask demo-bronze-key-11111 "$SHORT"); echo "$out"
echo "$out" | grep '^HTTP/1.1 200' >/dev/null
```

Then twelve short requests:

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

Nine pass here, not ten: the request of the check above was the first of
this minute. The refusal comes with about 270 tokens still unused, and the
first number of the header says so: it is 10, the request budget, with 0
left. A request must fit both budgets, and whichever ends first refuses.
(When both are empty in the same minute, the header names one of the two;
do not read more into it then.) The check sends short requests until one is
refused and expects the refusal to name the 10 budget:

```bash verify retry=5 delay=20
n=0; out=
for i in $(seq 1 12); do
  out=$(ask demo-bronze-key-11111 "$SHORT"); n=$i
  echo "$out" | grep '^HTTP/1.1 429' >/dev/null && break
done
echo "request $n: $out"
echo "$out" | grep '^HTTP/1.1 429 .*x-ratelimit-limit: 10, ' >/dev/null
```

## Cleanup

Delete what this tutorial created, in an order that leaves the shared
Gateway as it was: the policies and keys, the service, then the
AIGatewayRoute. When the last AIGatewayRoute of a Gateway goes, the AI
Gateway controller restarts the proxy once more, without the sidecar; the
last lines wait for that. The Envoy Gateway setting and the Redis are removed
the way llmisvc-traffic-control does it: the setting is taken out only when
it is there, so the cleanup can run twice.

```bash cleanup
kubectl delete -n "$NS" -f manifests/rate-limit-policy.yaml -f manifests/security-policy.yaml \
  -f manifests/api-keys.yaml --ignore-not-found
kubectl delete llminferenceservice demo-model -n "$NS" --ignore-not-found --wait=true
kubectl delete -n "$NS" -f manifests/aigateway-route.yaml --ignore-not-found
kubectl delete namespace "$NS" --ignore-not-found
# Take the rate limit setting out only if it is there: a second upgrade with
# "=null" would leave a line "rateLimit: null" in the configuration.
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

The Kind cluster itself is shared by the tutorials in this environment; remove
it with the environment's `teardown.sh` when you are done.

## What we learned

- A request limit counts calls, not work. Two requests to the same model
  cost 3 and 52 tokens here; only the answer's `usage` field says so.
- An AIGatewayRoute makes the Gateway read that field. Its controller adds
  the sidecar `ai-gateway-extproc` to the Gateway's proxy Pod and creates an
  HTTPRoute of the same name; the model and the scheduler stay as they are.
- An LLMInferenceService uses such a route through `route.http.refs`
  together with `gateway.refs`. KServe then deletes the route it had
  created, the service's URL becomes the root of the Gateway, and no Pod of
  the service restarts. Policies are attached to a route by name: the new
  route is open until its own SecurityPolicy is in place.
- A token budget is a rate limit rule with a `cost`: 0 when the request
  arrives, the sidecar's `llm_total_token` when the answer has gone out. The
  request that crosses the line is still answered (312 of 300 here); the
  next one gets 429.
- With two budgets a request must fit both. The first number of
  `x-ratelimit-limit` is the limit of the budget with the fewest units left
  and `x-ratelimit-remaining` is what it has left; on a 429 that was 300 when
  the tokens ran out and 10 when the requests ran out. The headers show one
  budget at a time, so a caller tracks its tokens from `usage` itself.
