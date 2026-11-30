# Who May Call and How Often - API Keys and Rate Limits at the Gateway

<!-- tut:header -->

<!-- Generated from tutorial.yaml by `./tut sync` — do not edit by hand. -->
> **Status:** 🚧 draft · **Tested with KServe:** v0.20.0 · **Environment:** [`kind-kserve/v1`](../../envs/kind-kserve/v1/) · **GPU:** not required
>
> 🌐 [한국어](README.ko.md)

<!-- /tut -->

An LLMInferenceService answers everyone who can reach its URL, as often as
they ask. When several teams or customers share one model, you want two
things in front of it: only callers with a valid **API key** get in, and the
number of requests a minute depends on the **tier** of the key (gold, silver,
bronze). This tutorial adds both with two Envoy Gateway policies attached to
the HTTPRoute that KServe created. The LLMInferenceService itself is not
changed, and the parts behind the Gateway, the scheduler that picks a Pod
(the EPP, behind the InferencePool) and vLLM, need to know nothing about keys
or tiers.

> **Key question:** how do you let only callers with a key reach a model
> through the Gateway, and give the gold tier 100 requests a minute and the
> bronze tier 10, without touching the model?

What you will learn:

- Where the two checks happen: in the Envoy proxy of the Gateway, before the
  request reaches the scheduler or a vLLM Pod. A refused request never costs
  the model anything.
- How an API key becomes a tier: the key is looked up in Secrets, the name it
  is stored under becomes a request header, and a caller cannot set that
  header itself. Here one key stands for one tier, so the budget belongs to
  the tier: everyone who holds the gold key shares it.
- What a *global* rate limit needs besides the policy: a rate limit service
  and Redis, where the counters live; and what "10 per minute" means exactly
  (a counter per clock minute, not the last 60 seconds).
- What a limit is counted for: by default every rule of the HTTPRoute counts
  on its own, and KServe's route has twelve of them; `shared: true` makes one
  budget for the whole route.
- How a caller sees its budget: the `x-ratelimit-*` response headers.

<a href="images/traffic-control-overview.svg" target="_blank"><img src="images/traffic-control-overview.svg" width="720" alt="A request with an x-api-key header enters the Envoy proxy of the Gateway. Step 1, the API key check, looks the key up in three Secrets, answers 401 when it is unknown, and otherwise sets the header x-user-tier to gold, silver or bronze. Step 2, the rate limit check, asks the rate limit service, which counts in Redis, and answers 429 when the tier's budget for this minute is used up. Step 3, the request goes on to the scheduler and a vLLM Pod as before."></a>

Click the picture to open it at full size. The numbers are the order in which
the proxy handles a request; the steps below add the parts in the same order.

## Step 0: Environment

This prepares a Kind cluster with KServe LLMInferenceService and its gateway
stack (see the environment link above) and creates the namespace used below. It
is safe to run again.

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

## Step 2: The service before any policy

Look first at what there is to protect. `gateway-url.sh` prints the URL of the
service on the shared Gateway (the worker node's address, the Gateway's
NodePort, then `/<namespace>/<name>`).

```bash run
GATEWAY_URL=$("$TUT_LIB/llmisvc/v1/gateway-url.sh" "$NS" demo-model)
echo "$GATEWAY_URL"
```

The two policies of this tutorial attach to an HTTPRoute, so look at the one
the controller created for the service. It has one rule per path it serves:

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

Twelve rules. The inference paths go to the InferencePool, where the
scheduler picks a Pod; everything else under the service's prefix, such as
`/v1/models`, goes straight to the vLLM Service. The route also answers the
same paths without the prefix and under `/publishers/...`. A policy attached
to the route covers all twelve. Remember the number; it matters in Step 6.

```bash verify
n=$(kubectl get httproute demo-model-kserve-route -n "$NS" -o jsonpath='{range .spec.rules[*]}x{"\n"}{end}' | grep -c x)
echo "rules in the route: $n"
test "$n" = 12
```

The name of the route is the name of the service plus `-kserve-route`
(KServe source, `pkg/controller/v1alpha2/llmisvc/router.go`); the policies
below refer to it by that name.

The next steps repeat the same request with different keys, so define two
small helpers: `code` prints only the HTTP status of a completion request
sent with the given API key (none when the key is empty), and `headers`
prints the status line and the rate limit headers of the answer.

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

Now a request without any key. The route can need a moment after the service
turns `Ready`, so the check retries until the answer is 200 and has no rate
limit header. (If you come back to this step after Step 4, the answer is 401:
the policy is already there, and the check passes on that.)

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

Anyone gets an answer, and there is no `x-ratelimit` header: nothing counts.

## Step 3: Give Envoy Gateway a rate limit service

A rate limit can be *local* (each Envoy proxy counts for itself) or *global*
(all proxies ask one rate limit service, so a tier has one budget however
many proxies there are). This cluster has one proxy Pod for the Gateway, so
a local limit would count the same here; with two proxy Pods a local "10 a
minute" becomes up to 20. A budget you promise to a tier has to be the global
kind. Envoy Gateway runs the rate limit service itself, but only when it is
told where to keep the counters: a Redis.

The steps of this section are a shared step (`envoy-rate-limit-backend`):
another tutorial that needs a global rate limit copies them as they are. The
manifest it applies:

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

Nothing limits anything yet: the service only counts what a policy asks it to
count. Whether it really reaches Redis shows in Step 6, where the counters
appear there.

## Step 4: API keys - who may call

A SecurityPolicy with `apiKeyAuth` makes the proxy look for a key in every
request of the route it is attached to. The keys live in Secrets. In each
Secret the **key** of an entry is the *client ID* and the **value** is the API
key that client sends:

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

Here the client IDs are the tier names: one Secret per tier, one key each.
That keeps the tutorial small, and it means a budget belongs to a tier, not
to a person: everyone who was given the gold key draws on the same 100
requests. (A budget per customer needs one client ID per customer and a rule
that counts per value of the header; the API has `type: Distinct` for that.
This tutorial does not go there.)

The policy names the Secrets, says where the key is found in a request
(`extractFrom`: the header `x-api-key`), and asks the proxy to put the client
ID it found into a header of the request it passes on
(`forwardClientIDHeader: x-user-tier`). So the scheduler and vLLM do receive
`x-user-tier`; they just have no use for it. `sanitize: true` removes the API
key itself from the request before it goes on (Envoy Gateway API reference),
so the key does not travel to the model server. `targetRefs` attaches the
policy to the HTTPRoute by name, in the same namespace.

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

Envoy Gateway reports under `status` whether it accepted the policy for the
Gateway the route belongs to:

```bash verify retry=6 delay=5
kubectl get securitypolicy llm-api-key-auth -n "$NS" \
  -o jsonpath='{range .status.ancestors[*]}{.ancestorRef.name}{": "}{range .conditions[*]}{.type}={.status}{" "}{end}{"\n"}{end}' \
  | grep 'kserve-ingress-gateway: Accepted=True'
```

Now the three cases. A policy reaches the proxy a moment after it is
accepted, so the check retries until all three answers are as expected.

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

Who answered the 401? The proxy. The body says so, and the policy covers the
whole route, so `/v1/models` asks for a key as well:

```bash verify
curl -s "${GATEWAY_URL}/v1/completions" -H 'Content-Type: application/json' -d "$BODY" \
  | grep 'Client authentication failed'
curl -s -o /dev/null -w '/v1/models without a key: %{http_code}\n' "${GATEWAY_URL}/v1/models" \
  | grep ': 401'
```

And vLLM never saw those requests. It writes one log line per request it
serves; five requests without a key add none:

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

This protects the way in through the Gateway, nothing else. A Pod inside the
cluster that calls the vLLM Service directly does not pass the proxy and is
not asked for a key; closing that way is a job for NetworkPolicy, outside
this tutorial.

## Step 5: Rate limits - how often

A BackendTrafficPolicy with `rateLimit` has one rule per tier. A rule's
`clientSelectors` picks the requests it applies to, here by the value of the
header `x-user-tier`, which the proxy has just set from the API key; `limit`
is the budget.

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

The order of the two checks is fixed inside the proxy, not by the order you
applied the policies: the API key filter runs before the rate limit filter
(Envoy Gateway source, `internal/xds/translator/httpfilters.go`), so the
header is there when the rule looks for it.

A gold request now comes back with three more headers. The policy needs a
moment to reach the proxy, so the check retries until they are there:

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

- `x-ratelimit-limit: 100, 100;w=60`: before the comma, the limit in force
  for this request; after it, the policy that limit comes from, "100 per
  window of 60 seconds". With one matching rule the two are the same number.
  The three headers do not always come in the same order.
- `x-ratelimit-remaining`: what is left in the present window. It will be
  lower for you when you run the step more than once in a minute.
- `x-ratelimit-reset`: seconds until the window ends. It counts down to the
  next full minute of the clock: the windows are the clock's minutes, not "the
  last 60 seconds". A caller that used its budget at second 55 can call again
  five seconds later. Step 7 shows the countdown.

## Step 6: Reach the limit

Send 15 requests with the bronze key, whose budget is 10 a minute:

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

Ten answers, then `429 Too Many Requests`, again from the proxy and not from
the model. If the clock passed a full minute while the loop ran, you see more
than ten 200s: two windows, two budgets. Run it again and you see fewer,
because the window was partly used. The check does not count on the clock: it
sends requests until one is refused, at most 11.

```bash verify
for i in $(seq 1 11); do c=$(code demo-bronze-key-11111); test "$c" = 429 && break; done
echo "refused after at most 11 requests: $c"
test "$c" = 429
```

The counters are in Redis. Each key is one rule on one path in one window;
its name ends with the second the window began (a multiple of 60: a full
minute), and its value is the count:

```bash run
for k in $(kubectl exec -n redis-system deployment/redis -- redis-cli --scan); do
  echo "$(kubectl exec -n redis-system deployment/redis -- redis-cli get "$k")  ...${k: -60}"
done
```

```text
1  ...demo-model-kserve-route/rule/0/match/0/*_rule-0-match-0_rule-0-match-0_1795968420
17  ...demo-model-kserve-route/rule/0/match/0/*_rule-2-match-0_rule-2-match-0_1795968420
```

Read a name from the right: the window, then the rule of the policy
(`rule-0` gold, `rule-2` bronze), then the rule of the HTTPRoute the request
came in on (`rule/0`, `/v1/completions`). Bronze stands at 17 here: the
requests it asked for, not the 10 it got. The counter goes on counting the
refused ones. Your numbers depend on how often the checks above retried. A
key stays a few minutes after its window ended, so when you run the step
again you also see older windows.

**One budget per path, or one for the route?** The last part of those names
is the catch. Envoy Gateway keeps a separate counter for every rule of the
HTTPRoute, and KServe's route has twelve (Step 2). So right now the bronze
tier is refused on `/v1/completions` and still has its full budget on every
other path:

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

"10 a minute" is really 10 a minute on each of twelve paths. `shared: true`
on a rule makes it one counter for everything the policy is attached to.
Apply the same policy with that one line added to each rule:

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

The shared counters are new ones, so bronze starts with a fresh 10. The check
uses them up on `/v1/completions` and then asks for `/v1/models` at once. It
retries because the changed policy needs a moment to reach the proxy:

```bash verify retry=6 delay=5
for i in $(seq 1 11); do test "$(code demo-bronze-key-11111)" = 429 && break; done
curl -s -o /dev/null -w 'bronze on /v1/models: %{http_code}\n' "${GATEWAY_URL}/v1/models" \
  -H 'x-api-key: demo-bronze-key-11111' | grep 'bronze on /v1/models: 429'
```

**The tier cannot be claimed.** A bronze caller that sends `x-user-tier:
gold` itself stays bronze: the proxy overwrites the header with the client ID
of the key. The answer still shows the bronze budget:

```bash verify
headers demo-bronze-key-11111 -H 'x-user-tier: gold' | grep -i '^x-ratelimit-limit: 10,'
```

**Tiers do not share.** While bronze is refused, gold and silver go on, each
with its own counter:

```bash verify
headers demo-gold-key-12345
test "$(code demo-gold-key-12345)" = 200
headers demo-silver-key-67890 | grep -i '^x-ratelimit-limit: 30,'
test "$(code demo-silver-key-67890)" = 200
```

**A key without a rule is not limited.** Keys can be added while the policy
stays as it is: Envoy Gateway watches the Secrets. Add a second entry to the
gold Secret, client ID `platinum`, as if a fourth tier had been planned but
its rate limit rule forgotten:

```bash run
kubectl patch secret api-keys-gold -n "$NS" --type merge -p '{"stringData":{"platinum":"demo-platinum-key-22222"}}'
```

The check retries until the new key is accepted (about three seconds in our
runs), then shows that nothing limits it: no rule matches `x-user-tier:
platinum`, so no counter, no header, no 429.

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

A rule has to exist for every tier. Take the entry out again; once it is
gone, that key gets 401 again, a few seconds later:

```bash run
kubectl patch secret api-keys-gold -n "$NS" --type merge -p '{"data":{"platinum":null}}'
```

```bash verify retry=6 delay=5
c=$(code demo-platinum-key-22222)
echo "platinum key after removal: $c"
test "$c" = 401
```

## Step 7: The window ends

Nothing has to be reset by hand. When the minute is over the bronze key
works again; the check waits for it (at most a minute). Watch
`x-ratelimit-reset` while it retries: it counts down to the full minute, and
the first answer of the new window says 60 again.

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

## Step 8: When Redis is gone

The counters live in Redis, so what happens when Redis is not there? Stop it
(the tutorial installed it, so it is ours to stop):

```bash run
kubectl scale deployment redis -n redis-system --replicas=0
kubectl wait --for=delete pod -l app=redis -n redis-system --timeout=60s
```

Then send bronze requests, whose budget was used up in Step 6:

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

Twelve bronze requests in a row, all 200, and no rate limit header: the rate
limit *fails open*. When the rate limit service cannot reach its counters,
the proxy lets requests through rather than refusing everyone. The API key
check does not depend on Redis and goes on refusing a caller without a key.
Whether failing open is right depends on what the limit is for; a limit that
protects a model from overload is gone while Redis is down.

Start Redis again. The counters start at zero, and the limits work again as
soon as the rate limit service reaches it:

```bash run
kubectl scale deployment redis -n redis-system --replicas=1
kubectl rollout status deployment redis -n redis-system --timeout=180s
```

```bash verify retry=12 delay=5
headers demo-bronze-key-11111 | grep -i '^x-ratelimit-limit: 10,'
```

## Cleanup

The policies and Secrets go with the namespace, but they are deleted first so
that nothing refers to the route while it disappears. Then the rate limit
setting is taken out of the Envoy Gateway release. `--reuse-values --set
...rateLimit=null` does not do that: Helm keeps the old value underneath (we
tried; the ConfigMap did not change). `--reset-then-reuse-values` starts from
the chart's defaults, puts the release's own values on top and then applies
the `null`, which removes the setting: after our runs the release had the
same values as before the tutorial and the ConfigMap no `rateLimit` entry.
Envoy Gateway then
removes the `envoy-ratelimit` Deployment, about a minute and a half later in
our runs, and the last line waits for that. The upgrade runs only when the
release has the setting: with nothing to remove, the `null` itself would be
stored and show up as a line `rateLimit: null`.

```bash cleanup
kubectl delete -n "$NS" -f manifests/rate-limit-policy-shared.yaml -f manifests/security-policy.yaml \
  -f manifests/api-keys.yaml --ignore-not-found
kubectl delete llminferenceservice demo-model -n "$NS" --ignore-not-found --wait=true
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
```

The Kind cluster itself is shared by the tutorials in this environment; remove
it with the environment's `teardown.sh` when you are done.

## What we learned

- Both checks run in the Envoy proxy of the Gateway, in a fixed order: API
  key first, rate limit second, then the route to the scheduler and vLLM. A
  401 or a 429 comes from the proxy; the model does no work for it. Only the
  way through the Gateway is guarded. The
  LLMInferenceService was not changed: the two policies point at the HTTPRoute
  the controller created, by its name.
- An API key becomes a tier through the Secrets: the entry's name is the
  client ID, `forwardClientIDHeader` writes it into `x-user-tier`, and the
  proxy overwrites whatever the caller put there. With one key per tier the
  budget is the tier's, shared by everyone who holds that key. A valid key
  whose client ID matches no rule is not limited at all.
- A global rate limit is three parts: the policy with one rule per tier, the
  `envoy-ratelimit` service Envoy Gateway starts once it knows a Redis, and
  Redis with one counter per rule and clock minute. The budget is per clock
  minute, so it comes back at the next full minute. Without Redis the limit
  fails open: everyone gets through.
- A limit is counted per rule of the HTTPRoute unless the rule says `shared:
  true`. KServe's route has twelve rules, so without it "10 a minute" would
  be 10 on every path.
- The caller sees its state in `x-ratelimit-limit`, `x-ratelimit-remaining`
  and `x-ratelimit-reset`, on every answer including the 429.
