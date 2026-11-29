<!-- tut-explainer source=README.md sha=0 by=codex reviewed=no -->
# 부하에 맞춰 늘고 줄기 - WVA와 KEDA 오토스케일링: 동작 원리

## 한 장으로 보기

![컨트롤러가 spec.scaling을 바탕으로 VariantAutoscaling과 ScaledObject를 만듭니다. Prometheus는 vLLM Pod에서 지표를 수집합니다. WVA는 HTTPS 프록시를 통해 그 값을 읽고 wva_desired_replicas를 내보냅니다. KEDA는 Prometheus에서 이 지표를 읽고, HPA는 KEDA에 이 값을 요청합니다. HPA는 Deployment의 복제본 수를 설정합니다](scaling-loop.svg)

숫자 하나가 이 흐름을 따라 순환합니다. vLLM Pod가 얼마나 차 있는지 보고하면
Prometheus가 그 값을 수집합니다. **WVA**(Workload Variant Autoscaler)는 이를
"복제본이 몇 개 필요한가"라는 값으로 바꾸고, **KEDA**는 그 값을
**HPA**(HorizontalPodAutoscaler)에 전달합니다. HPA가 Deployment를 변경하면
Pod가 보고하는 값도 달라집니다. 이 튜토리얼에서는 이 흐름을 하나씩 구성하고,
부하를 한 번 가해 각 구간에서 어떤 값이 전달되는지 확인합니다.

## 배울 내용

- `spec.scaling`을 설정하면 LLMInferenceService 컨트롤러가 어떤 객체를 만들고,
  이 설정을 제거하면 그 객체들도 어떻게 사라지는지 살펴봅니다(17-23단계, 37-38단계).
- WVA가 결정하고 KEDA와 HPA가 그 결정을 실행하는 과정에서
  Prometheus가 두 차례 중간 역할을 하는 방식을 살펴봅니다(6-16단계, 20-23단계).
- WVA가 두 지표의 값과 네 임계값을 바탕으로 "이 Pod가 차고 있다"고 판단하는 방법과
  이 튜토리얼에서 임계값을 낮춰야 했던 이유를 살펴봅니다(24-29단계).
- 두 번째 Pod를 만들라는 결정은 1분 안에 나오지만 Ready가 되기까지 몇 분이 걸리고,
  필요가 없어진 뒤 5분이 지나서야 삭제되는 이유를 살펴봅니다(27-36단계).

## 구성 요소

### 구성 요소가 세 가지인 이유

Kubernetes에는 Deployment의 Pod 수를 최솟값과 최댓값 사이에서 조절하는
HPA가 이미 있습니다. HPA가 자체적으로 아는 지표는 CPU와 메모리입니다.
그 밖의 값은 지표 API를 통해 받아야 합니다.

KEDA가 바로 그런 API 서버 역할을 합니다. KEDA를 설치하면 클러스터에
Service `keda/keda-operator-metrics-apiserver`를 가리키는 APIService
`v1beta1.external.metrics.k8s.io`가 생깁니다(10단계 뒤 probe). HPA가
*외부 지표*를 요청하면 API 서버가 그 요청을 KEDA에 전달합니다. KEDA는
ScaledObject가 지정한 곳에서 값을 가져옵니다. 여기서는 Prometheus 쿼리입니다.

KEDA와 HPA에는 "모델 서버가 꽉 찼다"는 것을 판단하는 로직이 없습니다. 그 판단은 WVA가 합니다.
WVA는 llm-d 프로젝트의 별도 컨트롤러로, 이번 실행에서는 `wva-system`
네임스페이스의 Pod 하나로 동작합니다(14단계 뒤 probe). WVA의 역할은
모델마다 숫자 하나를 내보내는 데까지입니다. 실제 복제본 수 조절은
이미 그 기능을 갖춘 두 구성 요소에 맡깁니다.

### `spec.scaling`이 만드는 객체

변경 전에는 네임스페이스에 VariantAutoscaling, ScaledObject, HPA가 모두
없습니다(17단계 뒤 probe). 튜토리얼에서는 LLMInferenceService의
`replicas: 1`을 `scaling`(최소 1, 최대 3, `wva.keda`)으로 바꿉니다(18단계).
몇 초 뒤 객체 세 개가 생깁니다(19단계에서는 `AGE 6s`로 표시됩니다).

| 객체 | 생성 주체 | 전달하는 내용 |
|---|---|---|
| VariantAutoscaling `demo-model-kserve-va` | LLMInferenceService 컨트롤러(소유자는 LLMInferenceService) | WVA에 Deployment `demo-model-kserve`를 관찰하도록 지정합니다. 모델은 `facebook/opt-125m`이고 복제본은 1~3개입니다. |
| ScaledObject `demo-model-kserve-keda` | LLMInferenceService 컨트롤러(소유자는 LLMInferenceService) | KEDA에 `prometheus` trigger 하나를 15초마다 조회해 같은 Deployment의 복제본 수를 1~3개로 조절하도록 지정합니다. |
| HPA `keda-hpa-demo-model-kserve-keda` | KEDA(소유자는 ScaledObject, 레이블은 `app.kubernetes.io/managed-by: keda-operator`) | 외부 지표 `s0-prometheus` 하나를 사용하며, 목표 평균값은 1입니다. |

(소유자와 필드는 23단계 뒤 probe에서 확인합니다.) LLMInferenceService에는
`ScalingReady=True` 상태 조건이 하나 더 생깁니다.

ScaledObject의 trigger에서 WVA 쪽과 KEDA 쪽이 연결됩니다(20단계).

```text
query:         wva_desired_replicas{variant_name="demo-model-kserve-va",exported_namespace="llmisvc-autoscaling"}
serverAddress: http://prometheus-kube-prometheus-prometheus.monitoring.svc:9090
threshold:     1
```

`threshold: 1`은 HPA의 "목표 평균값 1"이 됩니다. HPA는 지표를 Pod 수로
나눈 값이 1이 되도록 조절합니다. 따라서 HPA가 원하는 Pod 수는 지표 값과
같습니다. 확장할 때 HPA에 그대로 나타났습니다. 지표는 `2 / 1`이었고,
"현재 1개 / 목표 2개"였습니다(30단계 뒤 probe). 부하가 끝난 뒤에는
Pod가 2개이고 지표가 다시 1이어서 목표의 절반인 `500m/1`이 표시됐습니다
(34단계 뒤 probe).

VariantAutoscaling의 상태에도 WVA가 내보내는 값과 같은 숫자가 들어갑니다.
`desiredOptimizedAlloc.numReplicas: 1`은 `kubectl get` 출력의
`OPTIMIZED` 열에 표시됩니다(23단계 뒤 probe). 이 실행에서 KEDA가 읽은 값은
지표입니다. ScaledObject의 유일한 trigger가 Prometheus 쿼리이기 때문에
KEDA는 이 상태 필드를 읽지 않습니다.

### 중간에서 두 번 연결하는 Prometheus

이 흐름에서 값이 전달될 때마다 Prometheus를 거칩니다.

- Prometheus는 튜토리얼의 ServiceMonitor를 통해 15초마다 vLLM Pod에서
  지표를 수집합니다. 부하를 가하기 전에는 Pod가 하나이며, WVA가 사용하는 두 지표가 모두 0입니다(8단계).
- WVA는 Prometheus에 두 지표의 값을 요청합니다. WVA는 `https://`로 시작하는
  Prometheus URL만 받습니다. README에 따르면 작성자들이 일반 HTTP를
  사용했을 때 WVA가 시작 과정에서 멈췄습니다(이번 실행에서는 그 경우를 다시 확인하지 않았습니다).
  튜토리얼의 Prometheus는 HTTP를 사용하므로 `monitoring` 네임스페이스에
  작은 nginx Pod인 `prom-tls-proxy`를 두어 앞단에서 TLS를 처리합니다
  (11단계, 14단계 뒤 probe).
- WVA가 자체 `/metrics`에 `wva_desired_replicas`를 내보내면, Prometheus는
  WVA 차트에 포함된 ServiceMonitor를 통해 그 값을 수집합니다. 튜토리얼에서는
  이 ServiceMonitor에 `release: prometheus` 레이블을 붙입니다(13단계).
  README에 따르면 이 Prometheus는 해당 레이블이 붙은 ServiceMonitor만 사용합니다.
- KEDA는 LLMInferenceService 컨트롤러가 trigger에 적어 둔 주소에 일반
  HTTP로 접속해 Prometheus에 `wva_desired_replicas`를 요청합니다.
  컨트롤러는 ConfigMap `kserve/inferenceservice-config`의
  `autoscaling-wva-controller-config` 키에서 그 주소를 가져옵니다(15-16단계).

전체 흐름이 연결되기까지 30초가 채 걸리지 않습니다. 객체들은 21:58:24에
생성됐고, WVA는 21:58:46에 처음으로 지표 값을 받았습니다(`MetricsAvailable`
상태 조건, 23단계 뒤 probe). 부하 없이 안정된 상태에서는 `OPTIMIZED 1`,
ScaledObject의 `ACTIVE True`, HPA의 `TARGETS 1/1`, `REPLICAS 1`이 표시됩니다
(23단계).

### WVA는 여유를 보고 판단합니다

![KV 캐시 사용률을 보여 주는 두 눈금입니다. 기본 임계값에서는 0.80부터 포화되고 0.70부터 복제본을 하나 더 요청합니다. README에 따르면 이 부하에서 최고 사용률은 0.37로 두 값 모두에 미치지 않습니다. 낮춘 임계값에서는 0.30부터 포화되고 0.05부터 복제본을 하나 더 요청합니다. 이번 실행에서는 부하를 가한 지 약 30초 뒤에 0.05를 넘었습니다](saturation-thresholds.svg)

WVA는 Pod마다 vLLM 지표 두 개를 봅니다. `vllm:kv_cache_usage_perc`는
Pod의 KV 캐시 사용 비율입니다. KV 캐시는 vLLM이 처리 중인 요청의 토큰을
보관하는 메모리입니다. `vllm:num_requests_waiting`은 대기열에서 처리를
기다리는 요청 수입니다. WVA는 두 값을 ConfigMap에 설정된 네 임계값과
비교합니다(24단계에서 기본값 `kvCacheThreshold: 0.8`,
`queueLengthThreshold: 5`, `kvSpareTrigger: 0.1`, `queueSpareTrigger: 3`을 출력합니다).

이 절의 나머지 내용은 두 용어를 중심으로 설명합니다. README에서는 두 용어를 다음과 같이 정의합니다.

- Pod의 KV 캐시 사용률이 `kvCacheThreshold` 이상이거나 대기 중인 요청 수가
  `queueLengthThreshold` 이상이면 **포화** 상태입니다. WVA는 더 받아들일 여유가
  없는 상태를 포화라고 부릅니다. Pod는 계속 실행되며 요청에도 계속 응답합니다.
- **여유**는 포화 상태가 아닌 Pod에 남은 여유분입니다. 해당 Pod마다 기준값에서
  현재 값을 뺀 뒤 그 차이의 평균을 구합니다. 모든 Pod가 포화 상태이면 여유는 0입니다.

여유가 해당 기준값(`kvSpareTrigger`, `queueSpareTrigger`)보다 낮아지면 WVA는
복제본을 하나 더 요청합니다. 따라서 Pod가 그림의 빨간색 구간에 이르기 전에
WVA가 주황색 구간에서 반응합니다.

WVA 로그에서 이 값을 어떻게 해석하는지 볼 수 있습니다. 유휴 상태인 Pod에서는
임계값까지 남은 전체 폭이 *여유*로 표시됩니다. 임계값이 0.30과 3일 때는
`avgSpareKv: 0.3, avgSpareQueue: 3`입니다(26단계). 부하가 걸리면 여유가 줄고,
기준값 아래로 떨어지면 WVA는 복제본을 하나 더 요청합니다(29단계).

```text
Saturation analysis completed {"totalReplicas": 1, "nonSaturated": 1, "avgSpareKv": 0.2279824079164376, "avgSpareQueue": 3, "shouldScaleUp": true, "scaleUpReason": "KV spare Saturation low (0.228 < 0.250)", ...}
Processing decision for VA {"variant": "llmisvc-autoscaling/demo-model-kserve-va", "action": "scale-up", "current": 1, "target": 2}
```

0.30 - 0.228 = 0.072입니다. Pod의 KV 캐시가 7.2% 찼다는 뜻이며, 바로 앞
확인에서 Prometheus로부터 읽은 값과 같습니다(`peak KV cache use: 0.0720176`,
28단계). Pod는 아직 포화 상태에 이르지 않았고(`nonSaturated: 1`), 대기열에 있는
요청도 없었습니다(`running: 50  waiting: 0`, 28단계). WVA는 Pod가 포화되기
전에 *여유*가 줄어드는 것을 보고 두 번째 복제본을 요청했습니다. 부하가 계속되면서
Pod는 낮춘 임계값을 기준으로 실제로 포화됩니다. README에 따르면 최고 사용률은
37%로 30% 선을 넘습니다. 그래서 그림 아래쪽 눈금의 막대 끝에 "Pod 포화"라고
표시됩니다. 확장 결정은 그보다 훨씬 앞서 내려졌습니다.

임계값을 낮춘 이유는 무엇일까요? README에 따르면 요청 50개를 동시에 보내면
이 Pod의 KV 캐시 사용률은 최대 약 37%까지 올라가고, 대기열에 들어가는 요청은
없습니다. 따라서 기본값을 쓰면 70%부터 반응하므로 아무 변화도 일어나지 않습니다.
이번 실행에서는 낮춘 임계값으로 부하를 가해 동작을 확인했습니다. 기본 임계값으로는
부하를 가하지 않았습니다.

README는 WVA 소스 코드에서 확인한 규칙 두 가지를 덧붙입니다. 로그는 이 규칙과
일치하지만 로그만으로 입증할 수는 없습니다. 포화되지 않은 Pod의 부하를 Pod 하나를
줄인 상태로 나눠도 여유가 두 기준값을 모두 웃돌면 복제본 하나를 제거해도 "안전"합니다.
또한 WVA가 요청한 복제본 수 조절이 진행 중이면 해당 모델에 추가 변경을 하지 않습니다.

### 한 번의 부하를 시간순으로 보기

![실행 시간표입니다. 부하는 약 21:59:20부터 22:01:39까지 이어집니다. WVA는 21:59:46에 확장을 결정하고 HPA는 21:59:54에 복제본 수를 늘립니다. 새 Pod는 약 22:02:26에 Ready가 됩니다. WVA는 22:02:46에 축소를 결정하고 HPA는 22:07:40에 Pod를 삭제합니다](timeline.svg)

시간은 이번 실행에서 클러스터에 표시된 UTC 기준입니다.

**확장 결정은 몇 초 만에 반영됩니다.** 부하를 가하는 Pod가 약 21:59:20에
시작했습니다. 이 설치에서 WVA는 30초마다 분석합니다(32단계에서 결정 간격이
30초입니다). 21:59:46 분석에서 `scale-up`을 결정했고, 8초 뒤인 21:59:54에
HPA 이벤트 `New size: 2`가 기록됐습니다(29-30단계).

**새 Pod가 Ready가 되기까지는 몇 분이 걸립니다.** 그로부터 12초 뒤 새 Pod는
`Init:0/1` 상태였고(30단계 뒤 probe), 생성된 지 약 2분 30초 뒤에 Ready가
됐습니다(31단계). 부하는 요청 50개 중 50개에 응답한 상태로 22:01:39에
끝났습니다(33단계). 두 번째 Pod는 이 부하의 요청을 한 건도 처리하지 않았습니다.

**복제본이 2개에서 멈춘 이유.** `maxReplicas`는 3이고 첫 번째 Pod는
부하가 끝날 때까지 요청을 처리하고 있었습니다. 그런데도 `scale-up` 이후의
결정은 22:00:16부터 22:02:16까지 다섯 번 연속 `no-change`,
`current: 2, target: 2`로 표시됩니다(32단계). README가 WVA 소스 코드에서
확인한 두 번째 규칙이 그 이유를 설명합니다. WVA가 요청한 복제본 수 조절이
진행 중이면 해당 모델에 추가 변경을 하지 않습니다. 두 번째 Pod는 약
22:02:26에야 Ready가 됐으므로 다섯 번의 결정이 내려지는 동안 확장이 계속
진행 중이었습니다. 로그는 이 규칙과 일치하지만 로그만으로 입증할 수는 없습니다.

**축소는 WVA가 결정하고 HPA가 5분 뒤에 실행합니다.** 22:02:16의 결정은
여전히 `no-change`였습니다. 22:02:46 분석에서는 Pod 2개 모두 포화 상태가
아니었고(`totalReplicas: 2, nonSaturated: 2, scaleDownSafe: true`), WVA는
`scale-down`을 결정했습니다. `OPTIMIZED`는 다시 1이 됐습니다(32단계와 34단계,
34단계 뒤 probe). 그러고 나서 HPA에는 `500m/1`이 표시됐고 `REPLICAS 2`는
그대로였습니다. HPA의 `New size: 1; reason: All metrics below target` 이벤트는
WVA가 결정한 지 4분 54초 뒤인 22:07:40에 기록됐습니다(36단계). HPA 객체에는
`behavior` 설정이 없으므로(23단계 뒤 probe), README에서 설명하는 HPA의 기본
축소 대기 시간인 300초 안정화 구간이 적용됩니다. ScaledObject에
`cooldownPeriod: 120`도 있지만, 실제 대기 시간은 120초가 아니었습니다.

### `replicas`로 돌아가기

튜토리얼에서는 처음 매니페스트를 다시 적용합니다(37단계). 확인 결과는
`scaling objects left: none`으로 표시됩니다(38단계). probe에서도 해당
네임스페이스에 VariantAutoscaling, ScaledObject, HPA가 모두 사라졌고,
LLMInferenceService의 상태 조건 목록에서 `ScalingReady`가 빠진 것을 확인합니다
(38단계 뒤 probe).

## 단계별로 보기

이 페이지의 "N단계"는 README의 실행 및 확인 블록에 순서대로 1부터 38까지 번호를
붙인 실행 단계입니다. README의 "0단계"부터 "10단계"까지와는 별개의 번호입니다.

| 실행 단계 | 클러스터에서 일어나는 일 | 확인할 내용 |
|---|---|---|
| 1 | KServe(llmisvc)와 게이트웨이 스택이 있는 Kind 클러스터를 구성하고 네임스페이스를 생성합니다 | `llmisvc-autoscaling` |
| 2-3 | `replicas: 1`을 설정한 LLMInferenceService `demo-model`을 적용하고 Ready가 됩니다 | vLLM Pod 1개, 스케줄러 Pod 1개 |
| 4-5 | kube-prometheus-stack을 설치합니다 | NodePort 30091의 Prometheus |
| 6-8 | vLLM용 ServiceMonitor를 만들고 Prometheus에 두 지표가 나타납니다 | `0 demo-model-kserve-...`가 두 번 표시됩니다 |
| 9-10 | KEDA 2.18.0을 설치합니다 | `keda`의 Pod 3개, APIService `v1beta1.external.metrics.k8s.io` |
| 11-14 | TLS 프록시와 WVA 0.7.0을 설치하고 WVA의 ServiceMonitor에 레이블을 붙입니다 | `wva-system`의 WVA Pod, CRD `variantautoscalings.llmd.ai` |
| 15-17 | `inferenceservice-config`에 Prometheus URL을 넣고 컨트롤러를 다시 시작하면 웹훅이 응답합니다 | 드라이런 결과 `configured (server dry run)` |
| 18-19 | `replicas`를 `scaling`으로 바꾸면 객체 세 개가 생깁니다 | 이름 `-kserve-va`, `-kserve-keda`, `keda-hpa-...` |
| 20-23 | trigger가 출력되고 전체 흐름이 연결됩니다 | `wva_desired_replicas: 1`, `ACTIVE True`, `TARGETS 1/1` |
| 24-26 | 임계값을 낮추면 WVA가 재시작 없이 새 값을 사용합니다 | `avgSpareKv: 0.3, avgSpareQueue: 3` |
| 27-28 | 요청 50개로 부하를 가하면 KV 캐시가 차오릅니다 | `running: 50  waiting: 0`, 최고 사용률이 0.05를 넘습니다 |
| 29-30 | WVA가 `scale-up`을 결정하고 HPA가 복제본 수를 2로 설정합니다 | 21:59:46과 21:59:54 |
| 31-32 | 새 Pod가 Ready가 되고 WVA의 결정 목록이 표시됩니다 | `no-change, current 2, target 2` |
| 33 | 부하를 가하는 Pod의 실행이 끝납니다 | `50 of 50`, 22:01:39에 종료 |
| 34-36 | WVA가 `scale-down`을 결정하고 HPA가 Pod를 삭제합니다 | 22:02:46과 22:07:40 |
| 37-38 | `replicas: 1`로 돌아갑니다 | `scaling objects left: none` |

## 실행에서 확인한 README 밖의 내용

- KEDA와 HPA를 연결하는 구성 요소의 이름을 확인했습니다. HPA의 외부 지표 이름은
  `s0-prometheus`이며, `scaledobject.keda.sh/name` 레이블로 선택합니다.
  이 지표를 제공하는 APIService `v1beta1.external.metrics.k8s.io`는
  KEDA의 지표 API 서버를 가리킵니다.
- WVA의 `scale-down` 뒤에 HPA는 `500m/1 (avg)`를 표시합니다. 지표 값 1을
  Pod 2개로 나눈 결과입니다. README에서는 "0.5"로 쓰고, Kubernetes는
  `500m`으로 표시합니다.
- 시간은 README에 나온 값과 조금 다릅니다. WVA의 확장 결정에서 HPA가 반영하기까지
  8초가 걸렸습니다(README에서는 18초). 축소에는 4분 54초가 걸렸으며, README가
  보고한 범위인 4분 56초~5분 6초의 최솟값보다 2초 짧습니다. 실행마다 몇 초씩 차이가 납니다.

## 이해도 확인

1. `wva_desired_replicas`가 2이고 Pod 하나가 실행 중입니다. HPA는 어떤 값을 표시하고 어떤 조치를 하나요?
<details><summary>정답</summary>Pod당 지표 값과 목표값을 나란히 <code>2/1</code>로 표시합니다. 목표는 Pod당 평균 1이므로 HPA는 Pod 2개가 필요하다고 판단하고 Deployment의 복제본 수를 즉시 늘립니다.</details>

2. 이번 실행에서 대기열에 들어간 요청은 한 건도 없었습니다. 그런데도 WVA가 두 번째 복제본을 요청한 이유는 무엇인가요?
<details><summary>정답</summary>대기열에는 여유가 있었고 확장은 KV 캐시에서 결정됐습니다. 낮춘 임계값을 적용하면 Pod의 KV 캐시 여유는 0.30에서 사용률을 뺀 값입니다. 사용률이 5%를 넘자 여유가 기준값 0.25 아래로 떨어졌습니다. 로그에서도 <code>KV spare Saturation low (0.228 &lt; 0.250)</code>으로 확인할 수 있습니다.</details>

3. `cooldownPeriod`는 120초입니다. 두 번째 Pod가 WVA의 결정 후 2분이 아닌 약 5분 뒤에 삭제된 이유는 무엇인가요?
<details><summary>정답</summary>대기 시간은 HPA에서 정합니다. 여기서는 HPA에 별도의 <code>behavior</code>가 없으므로 기본 축소 동작을 따릅니다. 최근 300초 동안 HPA가 원했던 복제본 수 중 가장 큰 값을 유지합니다. README에 따르면 KEDA의 <code>cooldownPeriod</code>는 복제본 수를 0으로 줄일 때 적용되며, <code>minReplicas: 1</code>에서는 0으로 줄어들지 않습니다.</details>

4. KEDA와 WVA는 둘 다 Prometheus와 통신합니다. 왜 WVA만 `prom-tls-proxy`를 거치나요?
<details><summary>정답</summary>WVA는 <code>https://</code> Prometheus URL만 받습니다. 이 Prometheus는 일반 HTTP로 서비스를 제공하므로 프록시가 WVA를 위해 TLS를 처리합니다. KEDA의 trigger는 Prometheus Service의 일반 HTTP 주소를 직접 사용합니다.</details>

5. 두 번째 Pod가 Ready가 되기 전에 부하가 끝났습니다. 확장이 도움이 되지 않았나요?
<details><summary>정답</summary>네, 이번 2분짜리 부하에서는 두 번째 Pod가 요청을 한 건도 처리하지 못했습니다. 결정에는 약 30초가 걸렸지만, vLLM Pod가 Ready가 되기까지는 약 2분 30초가 걸렸습니다. 이런 오토스케일링은 Pod가 시작되는 데 걸리는 시간보다 오래 이어지는 부하에 도움이 됩니다.</details>

Based on a run of llmisvc-autoscaling with KServe v0.20.0 on 2026-11-28.
