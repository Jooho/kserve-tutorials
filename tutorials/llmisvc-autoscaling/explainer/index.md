<!-- tut-explainer source=README.md sha=0 by=claude reviewed=no -->
# Scale With the Load - WVA and KEDA Autoscaling: how it works

## In one picture

![The controller creates a VariantAutoscaling and a ScaledObject from spec.scaling. Prometheus scrapes the vLLM Pods; WVA reads those numbers through an HTTPS proxy and publishes wva_desired_replicas; KEDA reads that metric from Prometheus and the HPA asks KEDA for it; the HPA sets the replicas of the Deployment](scaling-loop.svg)

One number travels in a loop. The vLLM Pods report how full they are,
Prometheus collects that, **WVA** (Workload Variant Autoscaler) turns it into
"how many replicas do I want", **KEDA** hands that number to an **HPA**
(HorizontalPodAutoscaler), and the HPA changes the Deployment, which changes
what the Pods report. The tutorial builds this loop piece by piece, sends one
load through it and reads every hand-over.

## What you will learn

- What `spec.scaling` makes the LLMInferenceService controller create, and
  that removing it removes those objects again (steps 17-23, 37-38).
- Who decides and who acts: WVA decides, KEDA and the HPA carry out, and
  Prometheus stands between them twice (steps 6-16, 20-23).
- How WVA reads "this Pod is getting full" from two numbers and four
  thresholds, and why the thresholds had to be lowered here (steps 24-29).
- Why the second Pod is ordered within a minute, is ready only minutes later,
  and is removed five minutes after it is no longer needed (steps 27-36).

## The pieces

### Why three parts

Kubernetes already has a part that changes the number of Pods of a Deployment
between a minimum and a maximum: the HPA. By itself it knows CPU and memory.
Any other number has to be served to it through a metrics API.

KEDA is such a server. After its install the cluster has an APIService
`v1beta1.external.metrics.k8s.io` that points at the Service
`keda/keda-operator-metrics-apiserver` (probe after step 10): when an HPA asks
for an *external metric*, the API server passes the question to KEDA. KEDA
gets the answer from wherever a ScaledObject tells it to look: here, from a
Prometheus query.

Neither of them knows what "a model server is full" means. WVA does. It is a
separate controller from the llm-d project, one Pod in the namespace
`wva-system` in this run (probe after step 14). It does not scale anything
itself: it publishes one number per model and leaves the scaling to the two
parts that already do it.

### What `spec.scaling` creates

Before the change the namespace has no VariantAutoscaling, no ScaledObject and
no HPA (probe after step 17). The tutorial then replaces `replicas: 1` with
`scaling` (min 1, max 3, `wva.keda`) in the LLMInferenceService (step 18).
Seconds later three objects exist (step 19 lists them with `AGE 6s`):

| Object | Created by | What it says |
|---|---|---|
| VariantAutoscaling `demo-model-kserve-va` | the LLMInferenceService controller (owner: the LLMInferenceService) | to WVA: watch Deployment `demo-model-kserve`, model `facebook/opt-125m`, 1 to 3 replicas |
| ScaledObject `demo-model-kserve-keda` | the LLMInferenceService controller (owner: the LLMInferenceService) | to KEDA: scale the same Deployment 1 to 3 from one `prometheus` trigger, polled every 15 s |
| HPA `keda-hpa-demo-model-kserve-keda` | KEDA (owner: the ScaledObject, label `app.kubernetes.io/managed-by: keda-operator`) | one External metric `s0-prometheus`, target average value 1 |

(Owners and fields: probes after step 23.) The LLMInferenceService gets one
more condition, `ScalingReady=True`.

The trigger of the ScaledObject is where WVA's half and KEDA's half meet
(step 20):

```text
query:         wva_desired_replicas{variant_name="demo-model-kserve-va",exported_namespace="llmisvc-autoscaling"}
serverAddress: http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090
threshold:     1
```

`threshold: 1` becomes the HPA's "target average value 1": the HPA wants the
metric divided by the number of Pods to be 1. So the number of Pods it aims
at is the metric itself. During the scale up the HPA showed exactly that:
metric `2 / 1`, "1 current / 2 desired" (probe after step 30). After the
load, with two Pods and the metric back at 1, it showed `500m/1`: half of the
target (probe after step 34).

The VariantAutoscaling's status carries the same number WVA publishes:
`desiredOptimizedAlloc.numReplicas: 1`, shown by `kubectl get` in the column
`OPTIMIZED` (probe after step 23). The run shows KEDA reading the metric, not
this field: the ScaledObject's only trigger is the Prometheus query.

### Prometheus in the middle, twice

Every hand-over in the loop goes through Prometheus:

- Prometheus scrapes the vLLM Pods (the tutorial's ServiceMonitor, every
  15 s). Before any load both numbers WVA uses are 0 for the one Pod (step 8).
- WVA asks Prometheus for those numbers. WVA only accepts a Prometheus URL
  that starts with `https://`; the README says the authors tried plain HTTP
  and WVA stopped at start (this walk did not repeat that). The Prometheus of
  the tutorial serves HTTP, so a small nginx Pod, `prom-tls-proxy` in the
  namespace `monitoring`, puts TLS in front of it (step 11, probe after
  step 14).
- WVA publishes `wva_desired_replicas` on its own `/metrics`, and Prometheus
  scrapes it through the ServiceMonitor the WVA chart brings. The tutorial
  adds the label `release: prometheus` to it (step 13); the README explains
  that this Prometheus only uses ServiceMonitors with that label.
- KEDA asks Prometheus for `wva_desired_replicas`, over plain HTTP, at the
  address the LLMInferenceService controller wrote into the trigger. The
  controller takes that address from the key
  `autoscaling-wva-controller-config` of the ConfigMap
  `kserve/inferenceservice-config` (steps 15-16).

The loop is connected within half a minute. The objects were created at
21:58:24, and WVA had its first numbers at 21:58:46 (condition
`MetricsAvailable`, probe after step 23). The settled idle state is
`OPTIMIZED 1`, ScaledObject `ACTIVE True`, HPA `TARGETS 1/1`, `REPLICAS 1`
(step 23).

### How WVA decides: spare capacity

![Two scales of KV cache use. Default thresholds: saturated from 0.80, one more replica from 0.70; the README reports a peak of 0.37 for this load, which reaches neither. Lowered thresholds: saturated from 0.30, one more replica from 0.05; in the walk the load passed that about half a minute after it started](saturation-thresholds.svg)

WVA looks at two vLLM numbers per Pod: `vllm:kv_cache_usage_perc`, the share
of the Pod's KV cache in use (the memory where vLLM keeps the tokens of the
requests it is working on), and `vllm:num_requests_waiting`, the requests
that have not started yet. It compares them with four thresholds in a
ConfigMap (step 24 prints the defaults: `kvCacheThreshold: 0.8`,
`queueLengthThreshold: 5`, `kvSpareTrigger: 0.1`, `queueSpareTrigger: 3`).

Two words carry the rest of this section. The README states them this way:

- A Pod is **saturated** when its KV cache use is at or above
  `kvCacheThreshold`, or its waiting requests are at or above
  `queueLengthThreshold`. It is WVA's label for "full, nothing left to give";
  the Pod keeps running and keeps answering.
- **Spare** is what the Pods that are not saturated still have left: the
  threshold minus the current value, averaged over those Pods. When every Pod
  is saturated, the spare is 0.

WVA asks for one more replica when the spare falls below a trigger
(`kvSpareTrigger`, `queueSpareTrigger`), so it reacts in the orange zone of
the picture, before a Pod reaches the red one.

Its log shows how it reads them. For an idle Pod it prints the full distance
to the limits as *spare*: `avgSpareKv: 0.3, avgSpareQueue: 3` once the
thresholds are 0.30 and 3 (step 26). Under load the spare shrinks, and when
it falls below the trigger WVA wants one more replica (step 29):

```text
Saturation analysis completed {"totalReplicas": 1, "nonSaturated": 1, "avgSpareKv": 0.2279824079164376, "avgSpareQueue": 3, "shouldScaleUp": true, "scaleUpReason": "KV spare Saturation low (0.228 < 0.250)", ...}
Processing decision for VA {"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "scale-up", "current": 1, "target": 2}
```

0.30 - 0.228 = 0.072: the Pod's KV cache was 7.2% full, the same value the
check before it had read from Prometheus (`peak KV cache use: 0.0720176`,
step 28). The Pod was not saturated (`nonSaturated: 1`) and no request was
waiting (`running: 50  waiting: 0`, step 28). WVA asked for the second replica
because the *spare* was getting small, before the Pod was full. Later in the
load the Pod does get full by the lowered measure: the README reports a peak
of 37%, above the 30% line, which is why the bar in the lower scale of the
picture ends in "Pod saturated". The decision had been made long before.

Why lower the thresholds at all? The README reports that 50 requests at once
fill about 37% of this Pod's KV cache at the peak and never wait, so with the
defaults (react from 70%) nothing would happen. This walk did not run a load
with the default thresholds; it saw the lowered ones work.

The README adds two rules from WVA's source that the log lines fit but do not
prove on their own: removing a replica is "safe" when the load of the
unsaturated Pods, spread over one Pod fewer, still leaves spare above both
triggers; and while a scaling WVA asked for is still under way, it changes
nothing for that model.

### One load, minute by minute

![Timeline of the walk: the load runs from about 21:59:20 to 22:01:39; WVA decides scale-up at 21:59:46, the HPA follows at 21:59:54; the new Pod is ready about 22:02:26; WVA decides scale-down at 22:02:46; the HPA removes the Pod at 22:07:40](timeline.svg)

The times are from this walk (UTC, as the cluster prints them).

**Up: seconds.** The load Pod started about 21:59:20. WVA analyses every
30 seconds in this install (its decisions are 30 s apart in step 32). The
analysis at 21:59:46 decided `scale-up`; the HPA's event `New size: 2` is
from 21:59:54, eight seconds later (steps 29-30).

**New capacity: minutes.** The new Pod was in `Init:0/1` twelve seconds
after that (probe after step 30) and Ready about two and a half minutes after
it was created (step 31). The load had ended at 22:01:39 with 50 of 50
requests answered (step 33). The second Pod never served this load.

**Why it stopped at 2.** `maxReplicas` is 3, and the first Pod stayed busy
until the load ended. Still every decision after the `scale-up` reads
`no-change`, `current: 2, target: 2`, five times in a row from 22:00:16 to
22:02:16 (step 32). The reason is the second rule the README takes from
WVA's source: while a scaling WVA asked for is still under way, it changes
nothing for that model. The second Pod was not Ready before about 22:02:26,
so through all five decisions the scale-up was under way. The log fits that
rule; it does not prove it.

**Down: WVA first, then five minutes of HPA.** The decision at 22:02:16 was
still `no-change`. The analysis at 22:02:46 saw two Pods, none saturated
(`totalReplicas: 2, nonSaturated: 2, scaleDownSafe: true`), and WVA decided
`scale-down`; `OPTIMIZED` returned to 1 (steps 32 and 34, probe after
step 34). The HPA then showed `500m/1` and still `REPLICAS 2`.
Its event `New size: 1; reason: All metrics below target` is from 22:07:40,
4 minutes 54 seconds after WVA's decision (step 36). The HPA object has no
`behavior` set (probe after step 23), so this wait is the HPA's default for
scaling down, which the README names: a 300-second stabilization window.
`cooldownPeriod: 120` is in the ScaledObject too, but the wait was not 120
seconds.

### Back to `replicas`

The tutorial applies the first manifest again (step 37). The check reports
`scaling objects left: none` (step 38), a probe finds no VariantAutoscaling,
ScaledObject or HPA in the namespace, and the LLMInferenceService's condition
list no longer has `ScalingReady` (probes after step 38).

## Step by step

"Step N" on this page is a walk step: the README's run and verify blocks
counted in order, 1 to 38. It is not the README's "Step 0" to "Step 10".

| Walk step | What happens in the cluster | What to look at |
|---|---|---|
| 1 | Kind cluster with KServe (llmisvc) and the gateway stack, namespace created | `llmisvc-autoscaling` |
| 2-3 | LLMInferenceService `demo-model` with `replicas: 1` applied and Ready | one vLLM Pod, one scheduler Pod |
| 4-5 | kube-prometheus-stack installed | Prometheus on NodePort 30091 |
| 6-8 | ServiceMonitor for vLLM; both metrics in Prometheus | `0 demo-model-kserve-...` twice |
| 9-10 | KEDA 2.18.0 installed | three Pods in `keda`, APIService `v1beta1.external.metrics.k8s.io` |
| 11-14 | TLS proxy, WVA 0.7.0, label on WVA's ServiceMonitor | WVA Pod in `wva-system`, CRD `variantautoscalings.llmd.ai` |
| 15-17 | Prometheus URL into `inferenceservice-config`, controller restarted, webhook answers | dry run: `configured (server dry run)` |
| 18-19 | `replicas` replaced by `scaling`; three objects appear | names `-kserve-va`, `-kserve-keda`, `keda-hpa-...` |
| 20-23 | Trigger printed; loop connected | `wva_desired_replicas: 1`, `ACTIVE True`, `TARGETS 1/1` |
| 24-26 | Thresholds lowered; WVA uses them without a restart | `avgSpareKv: 0.3, avgSpareQueue: 3` |
| 27-28 | Load of 50 requests starts; KV cache fills | `running: 50  waiting: 0`, peak above 0.05 |
| 29-30 | WVA decides `scale-up`; HPA sets 2 | 21:59:46 and 21:59:54 |
| 31-32 | New Pod Ready; WVA's decisions listed | `no-change, current 2, target 2` |
| 33 | Load Pod finished | `50 of 50`, ended 22:01:39 |
| 34-36 | WVA decides `scale-down`; HPA removes the Pod | 22:02:46 and 22:07:40 |
| 37-38 | Back to `replicas: 1` | `scaling objects left: none` |

## What we saw that the README does not say

- The names of the pieces between KEDA and the HPA: the HPA's metric is an
  External metric called `s0-prometheus`, selected by the label
  `scaledobject.keda.sh/name`, and it is served through the APIService
  `v1beta1.external.metrics.k8s.io`, which points at KEDA's metrics API
  server.
- After WVA's `scale-down` the HPA shows `500m/1 (avg)`: the metric 1 divided
  by 2 Pods. The README says "0.5"; `500m` is how Kubernetes prints it.
- Timings differ a little from the README's: HPA 8 seconds after WVA's
  scale-up (README: 18), and 4 min 54 s for the scale down, two seconds less
  than the shortest the README reports (4 min 56 s to 5 min 6 s). The times
  vary from run to run by some seconds.

## Check yourself

1. `wva_desired_replicas` is 2 and one Pod runs. What does the HPA show, and what does it do?
<details><summary>Answer</summary>It shows the metric per Pod against its target: <code>2/1</code>. The target is an average of 1 per Pod, so it wants 2 Pods and raises the Deployment at once.</details>

2. No request ever waited in this run. Why did WVA still ask for a second replica?
<details><summary>Answer</summary>Because of the KV cache, not the queue. With the lowered thresholds the Pod's spare KV capacity (0.30 minus its use) fell below the trigger of 0.25 when the use passed 5%. The log says so: <code>KV spare Saturation low (0.228 &lt; 0.250)</code>.</details>

3. `cooldownPeriod` is 120 seconds. Why was the second Pod removed about five minutes after WVA's decision and not two?
<details><summary>Answer</summary>The wait came from the HPA, not from KEDA's cooldown. The HPA has no <code>behavior</code> of its own here, so it uses its default for scaling down: it keeps the highest number of replicas it wanted during the last 300 seconds. The README explains that <code>cooldownPeriod</code> is about scaling to zero, which does not happen with <code>minReplicas: 1</code>.</details>

4. KEDA and WVA both talk to Prometheus. Why does only WVA go through `prom-tls-proxy`?
<details><summary>Answer</summary>WVA only accepts an <code>https://</code> Prometheus URL and this Prometheus serves plain HTTP, so the proxy adds TLS for WVA. KEDA's trigger uses the plain HTTP address of the Prometheus Service directly.</details>

5. The load ended before the second Pod was ready. Was the scale up useless?
<details><summary>Answer</summary>For this two-minute load, yes: the Pod never served it. The decision took about half a minute, but a vLLM Pod took about two and a half minutes to become Ready. Autoscaling of this kind helps a load that lasts longer than a Pod's start.</details>

Based on a run of llmisvc-autoscaling with KServe v0.20.0 on 2026-11-28.
