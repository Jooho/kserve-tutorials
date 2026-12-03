<!-- tut-explainer source=README.md sha=0 by=claude reviewed=no -->
# Where Does the Time Go? - Tracing a Request from the Gateway to the Model: how it works

## In one picture

![A caller sends a request with a trace ID to the Envoy proxy of the Gateway. Envoy asks the scheduler 16 times and sends the request to the vLLM Pod. The proxy, the scheduler and vLLM each send their spans to Tempo; Grafana reads the traces from Tempo.](trace-flow.svg)

One request is handled by three programs: the Envoy proxy of the Gateway,
the scheduler and vLLM. Each of them can write down what it did and how long
it took, as **spans**, and send them to one place, Tempo. Spans that carry
the same **trace ID** make one **trace**: the story of one request. The
tutorial switches the three senders on one after the other, joins their
spans into one trace, and reads from it where the time of a request went.

## What you will learn

- A trace is nothing more than spans with the same trace ID, and each span
  names its parent. Three programs can write into one trace without knowing
  each other (walk steps 8-12, 21-23).
- The Gateway's proxy starts tracing without a restart, and only for the one
  Gateway the setting is attached to (steps 6-11).
- Two lines in the LLMInferenceService switch on tracing in the scheduler
  and in vLLM; both get new Pods (steps 16-20).
- Who hangs under whom in the joined trace, and why the scheduler's spans
  sit next to the proxy's and not inside them (step 23).
- How to read the time of one request from the spans: the Gateway, the
  scheduler, the queue, the prompt, the answer (steps 25-26).
- What happens when the caller sends no trace ID: two traces (steps 28-31).

## The pieces

### Span, trace, parent

A **span** is a record of one piece of work: a name, who sent it (the
*service*), when it started and how long it took. Every span carries a
**trace ID** and its own **span ID**, and usually the span ID of its
**parent**: the piece of work it is a part of. A **trace** is all spans with
one trace ID. Nobody assembles it at the time of the request; whoever shows
the trace later builds the tree from the parent IDs.

The trace ID travels with the request in an HTTP header, `traceparent`. It
holds four parts: a version, the trace ID, the span ID of the sender and a
flag. The tutorial's `ask` function sends, for example,
`traceparent: 00-<32 hex digits>-00000000000000aa-01`. The final `01` is the
flag; the README gives its meaning as "this trace is being recorded, record
your part too". That is how a caller decides for everyone after it. The
span ID `aa` is
made up: `curl` sends no spans, so that span never reaches Tempo. You meet
it again below as "not in this trace".

### Where spans go: Tempo, and Grafana to look

**Tempo** keeps traces. In the tutorial it is one Pod in the namespace
`tracing` with a Service that has two ports: 4317 receives spans (OTLP over
gRPC; OTLP is the OpenTelemetry protocol), 3200 answers queries over HTTP.
Its ConfigMap sets the storage to a local path; the README adds that this
path is an emptyDir, so the traces are gone when the Pod goes.

**Grafana** is the second Pod there, with Tempo as its only data source
(`url: http://tempo.tracing.svc.cluster.local:3200`). Its Service is a
NodePort, 30093. The tutorial itself reads traces with `kubectl get --raw`
through the API server and a small script, `scripts/trace-tree.py`; Grafana
is for you, in a browser, at the end.

Neither of them is asked by the request. They only receive what the three
senders decide to send, after the work is done.

### Sender 1: the Envoy proxy of the Gateway

The Gateway `kserve-ingress-gateway` is served by an Envoy proxy Pod in
`envoy-gateway-system`. Before step 6 there is no EnvoyProxy object in the
cluster and the Gateway's `spec.infrastructure` holds only a label. Step 6
creates an **EnvoyProxy** named `tracing` in the namespace `kserve` (settings
for a proxy: here, send spans to `tempo.tracing:4317`, for every request) and
points the Gateway at it with `spec.infrastructure.parametersRef`.

Two things to notice:

- The proxy Pod is not replaced. Step 11 prints its name and the start times
  of its two containers before and after: they are the same. The README says
  Envoy Gateway sends tracing to the running proxy as part of its
  configuration, the same way it sends routes.
- The setting belongs to this Gateway. It is attached to the Gateway object,
  not to the GatewayClass that all Gateways of that kind share.

From then on the proxy sends 18 spans for a request (step 10):

| Span | How many | What it is |
|------|----------|------------|
| `ingress` | 1 | the whole request, from its arrival at the proxy to the last byte of the answer |
| `ExternalProcessor.Process` | 16 | one call to the scheduler each |
| `router` | 1 | the proxy's call to the vLLM Pod |

The `router` span says where the request went: its attribute
`upstream_address` was `10.244.1.42:8000` in the walk, the IP of the vLLM
Pod at that time (steps 14-15), and `upstream_cluster` names the route and
the rule, `httproute/llmisvc-tracing/demo-model-kserve-route/rule/0`.

### Why 16 calls to the scheduler

Envoy does not send the request through the scheduler. It asks the
scheduler over ExtProc (Envoy's protocol for asking another program about a
request) which Pod to use, and then sends the request to that Pod itself.

The surprise is the number: 16 calls for one request. Step 7 counts the
path matches in the namespace's HTTPRoutes whose backend is the
InferencePool, and step 13 compares: 16 matches, 16 calls. The README's
explanation is that the proxy gets one ext_proc filter for each such match
and every one of them calls the scheduler. What the walk shows is that the
two numbers are equal. In the walk's trace the first call was the slow one:
its `gateway.request_orchestration` took 9.4 ms, the other fifteen 0.1 ms
each (step 25). The README saw the same in its runs and adds that the
scheduler Pod had just started.

The number is not fixed. It follows the routes in the namespace: on the
collection's learning path, where an earlier tutorial leaves one more route,
the README says it is 17.

### Senders 2 and 3: the scheduler and vLLM

Step 18 applies the same LLMInferenceService with two more lines:

```yaml
  tracing:
    exporterEndpoint: "http://tempo.tracing.svc.cluster.local:4317"
    samplerArg: "1"
```

Everything else comes from defaults that the cluster holds in an
LLMInferenceServiceConfig, `kserve-config-llm-tracing` (step 17): the
exporter `otlp`, the sampler `parentbased_traceidratio`, and a `samplerArg`
of `0.05`. The sampler decides which traces are kept. "Parent based" means:
if the caller already decided, follow the caller; the ratio is only for
requests nobody decided about. `0.05` would keep one in twenty of those,
which is why the tutorial sets `1`.

The LLMInferenceService is reconciled by `llmisvc-controller-manager`. After
the apply both Deployments have changed (step 19):

| | Scheduler `demo-model-kserve-router-scheduler` | vLLM `demo-model-kserve` |
|---|---|---|
| New argument | `--tracing=true` | `--otlp-traces-endpoint <Tempo>`, `--collect-detailed-traces all` |
| Environment seen after the apply | `OTEL_SERVICE_NAME=inference-scheduler`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_TRACES_EXPORTER=otlp`, `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG=1` | `OTEL_SERVICE_NAME=inference-server-decode` (the only one the step prints; the README says vLLM gets the other variables too) |
| Update strategy | `Recreate` | `RollingUpdate` |

The strategies matter for the minutes after the apply. `Recreate` stops the
old scheduler Pod before the new one runs, so for a while nobody answers
Envoy's question; the README measured HTTP 500 during that time. The vLLM
Deployment starts the new Pod first: in the walk the old Pod was still
`Terminating` when the new one was `Running`. That is why step 20 waits for
both rollouts and then asks for an HTTP 200 before it goes on.

The scheduler's log confirms the switch: `init OTel trace exporter`,
`type: otlp`.

### The joined trace

![The caller's span 00000000000000aa is not in the trace. Under it hang ingress and 16 gateway.request spans. Under ingress hang 16 ExternalProcessor.Process spans and router; under router hangs llm_request. Under each gateway.request hangs one gateway.request_orchestration.](span-tree.svg)

With all three senders on, one request with a `traceparent` gives one trace
of 51 spans (step 22): 18 from the proxy, 32 from the scheduler
(16 `gateway.request`, 16 `gateway.request_orchestration`), 1 from vLLM
(`llm_request`).

Step 23 prints who hangs under whom, and two lines of it deserve a stop:

- `llm_request` hangs under `router`. So vLLM did not get the caller's
  `traceparent` but one in which the proxy's `router` span is the sender.
  The README explains: Envoy replaces the header when it sends the request
  on.
- `gateway.request` hangs under `span 00000000000000aa, not in this trace`,
  the caller's made-up span, and so does `ingress`. You would expect each
  `gateway.request` under its `ExternalProcessor.Process`, because those are
  the two ends of one call. The README's reason, from the scheduler's
  source: the scheduler takes its parent from the `traceparent` among the
  request's headers that Envoy hands over with the call, and at that moment
  the header is still the caller's.

A consequence: the trace does not say which `gateway.request` answers which
`ExternalProcessor.Process`. Only the start times, pair after pair, hint at
it (step 25).

### Reading the time

The tree of step 25 and the attributes of `llm_request` (step 26) answer
the tutorial's question. vLLM writes its own times into the span because of
`--collect-detailed-traces all`. The numbers of the walk, as an example
(yours will differ; the README's run took 925 ms in all):

| Part | Time | Read from |
|------|------|-----------|
| The whole request | 1450 ms | `ingress` |
| The proxy and its 16 scheduler calls, before it calls the Pod | 77 ms | start of `router` |
| Between the proxy and vLLM | 16 ms | start of `llm_request` less start of `router` |
| vLLM: waiting in the queue | 0.4 ms | `gen_ai.latency.time_in_queue` |
| vLLM: reading the prompt (6 tokens) | 33 ms | `gen_ai.latency.time_in_model_prefill` |
| vLLM: writing the answer (20 tokens) | 1257 ms | `gen_ai.latency.time_in_model_decode` |

Almost nine tenths of this request is the model writing tokens. That tells
you what would help and what would not. A second replica would not have made
this request faster: it did not wait (`time_in_queue` under a millisecond).
A request that does wait for a busy Pod shows it in that same attribute.

One span cannot be read as time spent: an `ExternalProcessor.Process` span
lasts about as long as the whole request (1432 ms for the first one). It is
a connection that stays open while the request runs, not work. The work of
the scheduler is in `gateway.request_orchestration`.

### One trace or two

![Left: with traceparent from the caller there is one trace of 51 spans. Right: without it the proxy starts a trace of 19 spans that vLLM joins, and the scheduler starts another of 32 spans.](one-or-two-traces.svg)

Step 28 sends the same request without `traceparent`. Now nobody gave a
trace ID, and step 29 finds two new traces in Tempo:

- **The proxy's trace**, 19 spans: the proxy makes up a trace ID and passes
  it to the Pod, so `llm_request` is in it, as before.
- **The scheduler's trace**, 32 spans: the scheduler finds no `traceparent`
  in the request's headers and makes up its own trace ID. One
  `gateway.request` is the root and the other 15 have a `gateway.request`
  as their parent (step 31). The README reads it as: the first call starts
  the trace and the later calls hang under it.

The two traces describe the same request and share nothing that connects
them. If you want one picture of a request across the Gateway, the scheduler
and the model in this setup, the caller has to send a `traceparent`.

### A trace nobody asked for

Step 32 looks for a trace named `Overall Loading`. vLLM sends it once, when
it starts, with spans for the phases of its start-up. In the walk the whole
start took 60.6 s, of which `Prepare model` was 49.4 s (the README's run:
45 s and 33.5 s). The trace does not say what happens inside that phase, and
neither does the README. It is still the first place to look when a Pod
takes long to become ready.

## Step by step

"Step N" is the step of the walk (34 run and verify blocks); the README's
own step is in the second column.

| Walk step | README | What happens in the cluster | What to look at |
|-----------|--------|-----------------------------|-----------------|
| 1 | Step 0 | The environment is checked, the namespace `llmisvc-tracing` is created | `reusing` or a new cluster |
| 2-3 | Step 1 | The LLMInferenceService is created; two Pods come up: vLLM and the scheduler | both rollouts done, `condition met` |
| 4-5 | Step 2 | Namespace `tracing` with Tempo and Grafana, one Pod each | Tempo answers `ready` |
| 6 | Step 3 | EnvoyProxy `tracing` created in `kserve`; the Gateway points at it | the proxy Pod's name and start times, kept for later |
| 7-10 | Step 3 | One request with a trace ID; the proxy sends 18 spans | `16` route matches, `18 spans in all` |
| 11 | Step 3 | Nothing: a comparison | "before" and "now" are the same Pod with the same start times |
| 12-15 | Step 3 | The trace is read as a tree and by attribute | 16 calls for 16 matches; `upstream_address` is the vLLM Pod's IP |
| 16-17 | Step 4 | Nothing yet: the diff of the two manifests and the cluster's defaults | five new lines; `samplerArg` `0.05` by default |
| 18-20 | Step 4 | The tracing manifest is applied; scheduler and vLLM get new Pods | the new arguments and environment; HTTP 200 after the rollouts |
| 21-24 | Step 5 | One request with a trace ID; three senders | `51 spans in all`; `llm_request <- router`; `gateway.request <- span ...aa` |
| 25-27 | Step 6 | Nothing: the same trace is read for time | start of `router`, the six `gen_ai.latency` attributes |
| 28-31 | Step 7 | One request without `traceparent` | two trace IDs; 19 spans and 32 spans; "it is the root" |
| 32 | Step 8 | Nothing: a search in Tempo | `Overall Loading` and its phases |
| 33-34 | Step 9 | Nothing: a URL for Grafana's Explore view is printed, and the trace is fetched through Grafana's data source | `51 spans in all` again, this time through Grafana; open the URL yourself (the walk did not) |

Cleanup removes the `parametersRef` from the Gateway, then the EnvoyProxy,
the LLMInferenceService, the namespace and Tempo with Grafana.

## What we saw that the README does not say

- The walk's numbers are higher than the README's. The traced request took
  1450 ms and the Pod's start 60.6 s; the README's run 925 ms and 45 s. Of
  the walk's five requests, the two sent right after the Pods were replaced
  were the slow ones (1.58 s and 1.48 s, the second is the traced one); the
  other three took 0.94 to 1.19 s. So the walk cannot say whether the
  machine or the moment made it slower. The shape was the same both times: decode is by
  far the largest part, and the queue is empty.
- The scheduler says in its log that tracing is on: `init OTel trace
  exporter`, `type: otlp`.

## Check yourself

1. Tempo holds a trace with 18 spans, all from `kserve-ingress-gateway.kserve`. Which senders are switched on?

   <details><summary>Answer</summary>
   Only the Gateway's proxy: `ingress`, `router` and 16
   `ExternalProcessor.Process`. The scheduler and vLLM send nothing until the
   LLMInferenceService has `spec.tracing`.
   </details>

2. Why does `llm_request` hang under `router`, but `gateway.request` not under `ExternalProcessor.Process`?

   <details><summary>Answer</summary>
   vLLM gets the request from Envoy with a `traceparent` that names `router`
   as the sender. The scheduler reads the `traceparent` from the request's
   headers that Envoy hands over, and that is still the caller's, so its
   spans hang under the caller's span, next to `ingress`.
   </details>

3. A request without `traceparent` gives two traces. Which spans are in which, and what connects the two?

   <details><summary>Answer</summary>
   The proxy's trace has the proxy's 18 spans and `llm_request` (19). The
   scheduler's trace has its 32 spans. Nothing connects them; the caller has
   to send a trace ID to get one trace.
   </details>

4. A request takes 1450 ms, `time_in_queue` is 0.4 ms and `time_in_model_decode` is 1257 ms. Would a second replica make it faster?

   <details><summary>Answer</summary>
   No. It did not wait for the Pod; it spent its time writing tokens. A
   second replica helps requests whose `time_in_queue` is large.
   </details>

5. After `kubectl apply` of the manifest with `spec.tracing`, requests fail for a while. Why, and why not when the Gateway's tracing was switched on?

   <details><summary>Answer</summary>
   The scheduler's Deployment uses `Recreate`: the old Pod stops before the
   new one runs, and Envoy cannot ask anyone. The Gateway's proxy took its
   new setting while running: same Pod, same start times.
   </details>

Based on a run of llmisvc-tracing with KServe v0.20.0 on 2026-12-02.
