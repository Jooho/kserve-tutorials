<!-- tut-explainer source=README.md sha=0 by=claude reviewed=no -->
# Count Tokens, Not Only Requests - Token Limits with AIGatewayRoute: how it works

## In one picture

![A request passes the API key check and the rate limit check in the Envoy proxy and goes to a vLLM Pod picked by the scheduler. On the way back Envoy shows the answer to its sidecar ai-gateway-extproc, which reads usage.total_tokens; the proxy reports the number to envoy-ratelimit, which adds it to the tier's counter in Redis.](token-flow.svg)

A request limit is checked on the way in. A token limit cannot be: nobody
knows how many tokens an answer will use until the model has written it. So
the check on the way in only asks "is anything left?", and the charge happens
on the way back, with a number that a sidecar in the Gateway's proxy reads
from the answer. The tutorial adds that sidecar by creating an
**AIGatewayRoute**, moves the LLMInferenceService onto its route, and then
watches one tier run out of tokens.

## What you will learn

- Two requests that count the same can cost 3 and 52 tokens (steps 5-6).
- An AIGatewayRoute changes the Gateway's proxy Pod: it gets a third
  container that reads LLM answers (steps 11-13).
- A service can use a route it did not create, and what follows from that:
  a new URL, a deleted route, and policies that have to be attached to the
  new route (steps 14-24).
- A token budget is charged after the answer, so the request that crosses
  the line still gets its answer (steps 25-30).
- Two budgets on one tier: the first to run out refuses (steps 31-34).

## The pieces

### Why the Gateway cannot count tokens by itself

The token count of a request is in the body of the answer:
`"usage": {"total_tokens": 52}`. An HTTP proxy routes by path and headers and
normally does not read bodies. Step 6 of the walk shows the gap: `Hi` came
back with `tokens=3`, the long prompt with `tokens=52`, and nothing at the
Gateway looked at that number.

Two controllers work on the Gateway in this cluster. **Envoy Gateway**
(`envoy-gateway` in `envoy-gateway-system`) turns Gateways, HTTPRoutes and
policies into configuration for the Envoy proxy. The **Envoy AI Gateway**
(`ai-gateway-controller` in `envoy-ai-gateway-system`) sits beside it and
adds what is specific to LLM traffic. The AIGatewayRoute belongs to the
second one.

### What creating the AIGatewayRoute changes

Before step 12 the proxy Pod of the Gateway had two containers: `envoy` and
`shutdown-manager`, a helper from Envoy Gateway that lets Envoy finish its
open connections before the Pod stops (step 11). After step 12 the Gateway
had a Pod with another name and a third container, `ai-gateway-extproc`
(step 13): the old Pod was replaced.

What the probes showed about that container:

- Image `docker.io/envoyproxy/ai-gateway-extproc:v1.0.0`. It is an init
  container with `restartPolicy: Always`: Kubernetes starts such a container
  before the others and keeps it running next to them. That is what a
  *sidecar* is.
- It has no CPU or memory requests, so it adds nothing to what the node has
  to reserve.
- It shares a directory with `envoy` (`/etc/ai-gateway-extproc-uds`) and
  listens on a Unix socket there (`unix:///etc/ai-gateway-extproc-uds/run.sock`
  in its log). Envoy talks to it over that socket. *External processor* is
  Envoy's name for a helper that it hands requests and answers to while they
  pass.
- Its log lists the paths it understands, one "Registering processor" line
  each: `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`,
  `/v1/responses`, `/v1/models`, `/anthropic/v1/messages` and five more.
  The old URL of step 22, `/<namespace>/<name>/v1/completions`, is not on
  that list, and its answer was 404 with the body `unsupported path: ...`.
  The sidecar writes that answer itself: when no processor is registered
  for a path it returns 404 with exactly this body (Envoy AI Gateway source
  v1.0.0, `internal/extproc/server.go`). The walk showed the body and the
  list; the sender comes from the source.

The controller also wrote an HTTPRoute with the name of the AIGatewayRoute,
`demo-model-ai-route`, and two HTTPRouteFilters that its rules refer to. The
HTTPRoute has two rules, both for the path prefix `/`: the first sends the
request to the InferencePool, the second is named `route-not-found` and has
no backend, only a filter that writes an answer. It is there for requests
that no rule above it takes. Here the first rule has no condition besides
the prefix, so it takes every request and the second is never reached.

The replacement is the price: the Gateway is shared, and its only proxy Pod
was replaced when this AIGatewayRoute was created. The README says the same
happens once more when the AIGatewayRoute is deleted; the cleanup of the
walk deleted it and then waited for the proxy Deployment to finish a
rollout. The walk did not look at the Pod after that, did not test a second
AIGatewayRoute, and did not measure whether a request in flight survives
the replacement.

### One service, two routes, then one

![Three stages. First: only demo-model-kserve-route, created by KServe, at /namespace/name. Second: after the AIGatewayRoute, a second route demo-model-ai-route at the root of the Gateway, which answers without a key. Third: after the service refers to it, the KServe route is deleted, the old URL answers 404, and the SecurityPolicy and BackendTrafficPolicy attach to demo-model-ai-route.](two-doors.svg)

After step 12 the namespace had two HTTPRoutes (step 14). The new route and
the inference paths of KServe's route name the same InferencePool as
backend, so both lead to the same vLLM Pod. At that moment
the model could be reached at the root of the Gateway without a key (step
16: `200`, `tokens=52`). The walk sent no request to the old URL while both
routes existed.

Step 19 changes two fields of the LLMInferenceService:

```yaml
router:
  route:
    http:
      refs:
        - name: demo-model-ai-route
  gateway:
    refs:
      - name: kserve-ingress-gateway
        namespace: kserve
```

`route.http.refs` says "use this route, do not create one". The service is
reconciled by `llmisvc-controller-manager`, and what it did was visible right
after (step 20 and its probes):

- it deleted `demo-model-kserve-route`; one HTTPRoute was left;
- `status.url` became the root of the Gateway (e.g. `http://172.18.0.5/`);
- every condition was `True`, among them `HTTPRoutesReady`,
  `InferencePoolReady` and `Ready`; one condition was new, `GatewaysReady`,
  which the service did not have with `gateway: {}`;
- the two Pods of the service kept their start time (step 21).

`gateway.refs` has to come with it. The admission webhook refuses a service
with its own route and a managed Gateway; step 18 shows the message ("custom
HTTP routes ... cannot be used with a managed gateway").

A policy names its route. The SecurityPolicy and the BackendTrafficPolicy of
this tutorial have `targetRefs` with `kind: HTTPRoute, name:
demo-model-ai-route`. Nothing carries a policy from one route to another: the
new route answered without a key until step 23 attached the key check to it.

### Charging after the answer

The BackendTrafficPolicy has six rules. Three are request limits. The other
three have a `cost`:

```yaml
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

Read it as two moments. When the request arrives it costs 0: the proxy asks
the rate limit service only whether the budget is already used up. When the
answer has gone out it costs whatever stands under `llm_total_token` in the
metadata of that request, and that is the number the sidecar took from
`usage.total_tokens`. The name `llm_total_token` is chosen in
`llmRequestCosts` of the AIGatewayRoute; the policy only has to use the same
name.

![Bar chart of the bronze token counter after each of eight requests of 52 tokens. It rises 52, 104, 156, 208, 260, then 312 after request 6, which is over the limit of 300. Requests 1 to 6 are answered with 200; requests 7 and 8 get 429 and add nothing.](token-budget.svg)

Step 27 is that picture as output: six answers with `tokens=52`, then two
`429`. Step 29 reads the counters from Redis: the bronze token counter stood
at `312`, exactly six times 52, and the bronze request counter at `9` (eight
requests of the loop and one of the check, refused ones included).

The rate limit service itself is `envoy-ratelimit`, a Deployment that Envoy
Gateway creates once it has a Redis address. Its log shows the two
connections it needs: it gets its rules from Envoy Gateway ("Dialing xDS
Management Server: 'envoy-gateway:18001'") and keeps its counters in Redis
("connecting to redis on redis.redis-system.svc.cluster.local:6379").

### What the headers tell a caller

Once the BackendTrafficPolicy was attached (from step 26 on), the answers to
requests with a key, 200 and 429 alike, carried `x-ratelimit-limit` and
`x-ratelimit-remaining`. The list in
`x-ratelimit-limit` names both limits of the tier. The first number and
`x-ratelimit-remaining` describe only one budget: the one with the fewest
units left, requests and tokens compared as plain numbers.

| Step | Request | `x-ratelimit-limit` | `x-ratelimit-remaining` |
|---|---|---|---|
| 26 | gold, short | `100, 100;w=60, 5000;w=60` | 99 |
| 27 | bronze, long, 1st | `10, 10;w=60, 300;w=60` | 9 |
| 27 | bronze, long, 6th | `10, 10;w=60, 300;w=60` | 4 |
| 27 | bronze, long, 7th (429) | `300, 10;w=60, 300;w=60` | 0 |
| 33 | bronze, short, 10th (429) | `10, 10;w=60, 300;w=60` | 0 |

At the 6th long request 40 tokens and 4 requests were left; 4 is the smaller
number, so the headers talked about requests. One answer later the tokens
were at 0 and the headers switched. The headers do not show the token
balance earlier. The budget belongs to the tier, so to know it earlier the
holders of a key would have to add up `usage.total_tokens` of all their
answers.

## Step by step

| README step | Walk steps | What happens in the cluster | What to look at |
|---|---|---|---|
| 0 Environment | 1 | Kind cluster with the llmisvc controller, Envoy Gateway and the Envoy AI Gateway | `ai-gateway-controller` runs in `envoy-ai-gateway-system` |
| 1 Deploy | 2-3 | LLMInferenceService `demo-model`, its HTTPRoute, InferencePool, two Pods | `router: {route: {}, gateway: {}}` in the manifest |
| 2 One request is not one cost | 4-6 | two requests through KServe's route | `tokens=3` and `tokens=52` |
| 3 Keys and rate limit service | 7-10 | three Secrets; Redis; `envoy-ratelimit` appears | `rateLimit` with `type: Redis` in the ConfigMap |
| 4 AIGatewayRoute | 11-16 | proxy Pod replaced with a sidecar; second HTTPRoute | three container names; `200` without a key at the root |
| 5 Give the service the route | 17-22 | KServe's route deleted, URL becomes the root | webhook message; `status.url`; start times; `404` on the old URL |
| 6 Key check | 23-24 | SecurityPolicy on the new route | `401` without a key, `200` with the gold key |
| 7 Two budgets | 25-26 | BackendTrafficPolicy with six rules | both budgets in `x-ratelimit-limit` |
| 8 Out of tokens | 27-31 | six answers, then 429; counters in Redis | `312`; first number of the header turns to 300 |
| 9 Out of requests | 32-34 | new minute, short prompts | 429 with the first number 10 |

## What we saw that the README does not say

- The sidecar registers eleven paths in its log, among them chat
  completions, embeddings and Anthropic-style messages. The tutorial uses
  one of them, `/v1/completions`.
- The sidecar reads its configuration from a file
  (`/etc/filter-config/filter-config.yaml`) and watches it: its log says
  "start watching the config file ... interval=5s" and has four "loading a
  new config" lines in its first 15 seconds. The walk did not change the
  AIGatewayRoute while the proxy ran, so it did not show what such a change
  does.
- The scheduler is consulted the same way the sidecar is. The log of
  `ai-gateway-controller` has lines "adding inference pool ext proc filter"
  for `demo-model-inference-pool`: a second external processor, the endpoint
  picker (EPP), is asked by Envoy which Pod to use. The request itself goes
  from Envoy to the vLLM Pod: the vLLM log shows `POST /v1/completions` from
  the proxy Pod's address.
- The status of both policies names the Gateway as ancestor, with the
  condition `Accepted`; the README checks only that condition.

## Check yourself

1. The bronze tier has 300 tokens a minute. Why did it get 312?
<details><summary>Answer</summary>Because a request is charged after its answer. The sixth request arrived with 40 tokens left, was let in, and its answer used 52. Only the next request found the budget empty.</details>

2. After step 12 the model answered at the root of the Gateway without an API key. Was something broken?
<details><summary>Answer</summary>No. A policy is attached to one route by name. The new route <code>demo-model-ai-route</code> had no SecurityPolicy yet; step 23 gave it one. Whoever adds a route to a model has to attach the policies again.</details>

3. Which component reads <code>usage.total_tokens</code>, and which one adds it to the counter?
<details><summary>Answer</summary>The sidecar <code>ai-gateway-extproc</code> in the proxy Pod reads it and stores it as <code>llm_total_token</code> for the request. The proxy reports that value to <code>envoy-ratelimit</code>, which adds it to the counter in Redis. The rate limit service never sees the answer.</details>

4. A bronze caller gets a 429 with <code>x-ratelimit-limit: 10, 10;w=60, 300;w=60</code>. Which budget is empty?
<details><summary>Answer</summary>The request budget: the first number is the limit of the budget with the fewest units left, and <code>x-ratelimit-remaining</code> is 0. When the tokens ran out in step 27, the first number was 300.</details>

5. Why does the service need <code>gateway.refs</code> when it only wanted another route?
<details><summary>Answer</summary>The admission webhook does not accept a service that brings its own route but leaves the choice of the Gateway to KServe (<code>gateway: {}</code>). Step 18 shows its message. A service with its own route also names its Gateway.</details>

Based on a run of llmisvc-aigateway-route with KServe v0.20.0 on 2026-11-30.
