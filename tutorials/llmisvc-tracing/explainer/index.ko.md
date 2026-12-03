<!-- tut-explainer source=README.md sha=0 by=codex reviewed=no -->
# 어느 구간에서 시간이 걸릴까요? - Gateway에서 모델까지 요청 추적하기: 동작 원리

## 한눈에 보기

![호출자가 trace ID를 담아 Gateway의 Envoy 프록시로 요청을 보냅니다. Envoy는 스케줄러에 16번 문의한 뒤 vLLM Pod로 요청을 보냅니다. 프록시, 스케줄러, vLLM은 각각 span을 Tempo로 보내고, Grafana는 Tempo에서 trace를 조회합니다.](trace-flow.svg)

요청 하나를 처리하는 데 Gateway의 Envoy 프록시, 스케줄러, vLLM이 관여합니다. 각 프로그램은 어떤 작업을 했고 얼마나 걸렸는지 **span**에 기록해 Tempo로 보낼 수 있습니다. 같은 **trace ID**를 가진 span을 모으면 요청 하나의 처리 과정을 보여 주는 **trace**가 됩니다. 이 튜토리얼에서는 세 프로그램의 추적을 차례로 켭니다. span을 하나의 trace로 모아 요청을 처리하는 데 걸린 시간을 구간별로 살펴봅니다.

## 배울 내용

- trace는 trace ID가 같은 span을 모은 것입니다. 각 span은 자신의 부모를 가리킵니다. 세 프로그램은 서로를 몰라도 하나의 trace에 span을 남길 수 있습니다(실습 8~12단계, 21~23단계).
- Gateway의 프록시는 재시작 없이 추적을 시작합니다. 설정은 연결한 Gateway 하나에만 적용됩니다(6~11단계).
- LLMInferenceService에 두 줄을 추가하면 스케줄러와 vLLM의 추적이 켜집니다. 두 프로그램 모두 새 Pod에서 실행됩니다(16~20단계).
- 하나로 모인 trace에서 span의 부모를 확인합니다. 스케줄러의 span이 프록시의 span과 나란히 놓이는 이유를 살펴봅니다(23단계).
- Gateway 처리, 스케줄러 호출, 대기열, 프롬프트 처리, 답변 생성에 걸린 시간을 span에서 읽습니다(25~26단계).
- 호출자가 trace ID를 보내지 않으면 trace가 두 개 생깁니다(28~31단계).

## 구성 요소와 동작 원리

### span, trace, 부모 span

**span**은 작업 하나를 기록합니다. 기록에는 작업 이름, span을 보낸 프로그램(*서비스*), 시작 시점, 소요 시간이 담깁니다. 모든 span에는 **trace ID**와 고유한 **span ID**가 있습니다. 보통 그 작업을 포함하는 **부모 span**의 span ID도 담깁니다. **trace**는 trace ID가 같은 span 전체입니다. 요청을 처리하는 동안에는 span을 하나로 모으지 않습니다. 나중에 trace를 표시할 때 부모 span의 ID를 따라 트리를 구성합니다.

trace ID는 HTTP 헤더 `traceparent`에 담겨 요청과 함께 전달됩니다. 헤더는 버전, trace ID, 보낸 쪽의 span ID, 플래그까지 네 부분으로 구성됩니다. 예를 들어 튜토리얼의 `ask` 함수는 `traceparent: 00-<32 hex digits>-00000000000000aa-01`을 보냅니다. 마지막 `01`은 플래그입니다. README에서는 "이 trace를 기록 중이니 각자 맡은 구간도 기록하세요"라는 뜻이라고 설명합니다. 이렇게 호출자가 이후 모든 구성 요소의 기록 여부를 결정합니다. span ID `aa`는 지어낸 값입니다. `curl`은 span을 보내지 않으므로 이 span은 Tempo에 도착하지 않습니다. 아래에서는 이 span이 `not in this trace`로 표시됩니다.

### span을 저장하는 Tempo와 trace를 보여 주는 Grafana

**Tempo**는 trace를 저장합니다. 튜토리얼에서는 `tracing` 네임스페이스에 Pod 하나로 배포합니다. Service의 4317번 포트는 OTLP(gRPC)로 span을 받습니다. OTLP는 OpenTelemetry 프로토콜입니다. 3200번 포트는 HTTP 조회에 응답합니다. ConfigMap은 로컬 경로에 데이터를 저장하도록 설정합니다. README에서 설명하듯 이 경로는 emptyDir에 있으므로 Pod가 사라지면 trace도 사라집니다.

**Grafana**는 같은 네임스페이스의 두 번째 Pod입니다. 데이터 소스는 Tempo 하나입니다(`url: http://tempo.tracing.svc.cluster.local:3200`). Grafana의 Service는 30093번 NodePort로 노출됩니다. 튜토리얼은 API 서버를 통해 `kubectl get --raw`로 trace를 조회하고, `scripts/trace-tree.py`로 그 결과를 읽습니다. 마지막에 브라우저에서 Grafana로 trace를 살펴봅니다.

요청을 처리할 때 Tempo나 Grafana에 문의하지 않습니다. 세 프로그램은 각자의 작업이 끝난 뒤 전송하기로 한 span만 보냅니다.

### 전송 주체 1. Gateway의 Envoy 프록시

`envoy-gateway-system`의 Envoy 프록시 Pod가 Gateway `kserve-ingress-gateway`의 요청을 처리합니다. 6단계 전에는 클러스터에 EnvoyProxy 객체가 없고, Gateway의 `spec.infrastructure`에는 레이블만 있습니다. 6단계에서 `kserve` 네임스페이스에 `tracing`이라는 **EnvoyProxy**를 만듭니다. 이 설정은 모든 요청의 span을 `tempo.tracing:4317`로 보내도록 프록시에 지시합니다. Gateway의 `spec.infrastructure.parametersRef`로 이 객체를 참조합니다.

두 가지를 확인합니다.

- 프록시 Pod는 교체되지 않습니다. 11단계에서 설정 전후의 Pod 이름과 컨테이너 두 개의 시작 시각을 출력합니다. 모두 그대로입니다. README에 따르면 Envoy Gateway는 경로 설정을 전달할 때와 같은 방식으로 추적 설정을 실행 중인 프록시에 전달합니다.
- 설정은 이 Gateway에만 적용됩니다. 같은 종류의 모든 Gateway가 공유하는 GatewayClass에는 연결하지 않습니다. 새 설정은 이 Gateway 객체에 직접 연결합니다.

이제 프록시는 요청 하나에 span 18개를 보냅니다(10단계).

| span | 개수 | 기록하는 구간 |
|------|------|---------------|
| `ingress` | 1 | 요청이 프록시에 도착한 시점부터 응답의 마지막 바이트를 보낼 때까지 |
| `ExternalProcessor.Process` | 16 | 스케줄러 호출마다 하나씩 |
| `router` | 1 | 프록시가 vLLM Pod를 호출하는 구간 |

`router` span을 보면 요청이 어디로 갔는지 알 수 있습니다. 실습에서 `upstream_address`는 당시 vLLM Pod의 IP를 담은 `10.244.1.42:8000`이었습니다(14~15단계). `upstream_cluster`에는 경로와 규칙을 나타내는 `httproute/llmisvc-tracing/demo-model-kserve-route/rule/0`이 표시됩니다.

### 스케줄러를 16번 호출하는 이유

Envoy가 보내는 요청은 스케줄러를 거치지 않습니다. Envoy는 요청이 어느 Pod로 가야 하는지 스케줄러에 ExtProc로 묻습니다. ExtProc는 Envoy가 다른 프로그램에 요청 처리에 관해 문의할 때 쓰는 프로토콜입니다. Pod가 정해지면 Envoy가 해당 Pod로 요청을 직접 보냅니다.

놀라운 점은 호출 횟수입니다. 요청 하나에 스케줄러를 16번 호출합니다. 7단계에서는 네임스페이스에서 InferencePool을 백엔드로 쓰는 HTTPRoute의 경로 일치 조건을 셉니다. 13단계에서는 조건과 호출의 개수를 비교합니다. 조건 16개에 호출 16번입니다. README는 이런 조건마다 프록시에 ext_proc 필터가 하나씩 설정되고, 각 필터가 스케줄러를 호출한다고 설명합니다. 실습에서 확인한 것은 두 수가 같다는 점입니다. 실습의 trace에서는 첫 호출이 가장 오래 걸렸습니다. 첫 `gateway.request_orchestration`에는 9.4 ms가, 나머지 열다섯 번에는 각각 0.1 ms가 걸렸습니다(25단계). README에서도 같은 경향을 확인했고, 당시 스케줄러 Pod가 막 시작한 상태였다고 설명합니다.

호출 횟수는 고정되어 있지 않습니다. 네임스페이스에 있는 경로에 따라 달라집니다. README에 따르면 컬렉션의 학습 경로를 따라가며 앞선 튜토리얼에서 만든 경로가 하나 더 남아 있으면 17번 호출합니다.

### 전송 주체 2와 3. 스케줄러와 vLLM

18단계에서 기존 LLMInferenceService에 설정 두 줄을 추가해 다시 적용합니다.

```yaml
  tracing:
    exporterEndpoint: "http://tempo.tracing.svc.cluster.local:4317"
    samplerArg: "1"
```

나머지는 클러스터의 LLMInferenceServiceConfig인 `kserve-config-llm-tracing`의 기본값을 따릅니다(17단계). `exporter`는 `otlp`, 샘플러는 `parentbased_traceidratio`, `samplerArg`는 `0.05`입니다. 샘플러는 어떤 trace를 남길지 결정합니다. 부모 기반 샘플링은 호출자가 이미 결정한 경우 그 결정을 따릅니다. 결정이 없는 요청에만 비율을 적용합니다. `0.05`면 이런 요청 스무 건 중 한 건만 기록하므로, 튜토리얼에서는 `1`로 설정합니다.

`llmisvc-controller-manager`가 LLMInferenceService의 설정을 반영합니다. 매니페스트를 적용하면 두 Deployment가 모두 바뀝니다(19단계).

| | 스케줄러 `demo-model-kserve-router-scheduler` | vLLM `demo-model-kserve` |
|---|---|---|
| 새 실행 인수 | `--tracing=true` | `--otlp-traces-endpoint <Tempo>`, `--collect-detailed-traces all` |
| 적용 후 확인한 환경 변수 | `OTEL_SERVICE_NAME=inference-scheduler`, `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_TRACES_EXPORTER=otlp`, `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG=1` | `OTEL_SERVICE_NAME=inference-server-decode` (실습 단계에서는 이 변수만 출력합니다. README에 따르면 vLLM에도 나머지 환경 변수가 전달됩니다.) |
| 업데이트 전략 | `Recreate` | `RollingUpdate` |

업데이트 전략에 따라 설정을 적용한 직후 몇 분 동안의 동작이 달라집니다. `Recreate`는 새 스케줄러 Pod를 실행하기 전에 기존 Pod를 종료합니다. 그동안 Envoy의 문의에 응답할 스케줄러가 없습니다. README의 실행에서는 이때 HTTP 500 응답을 받았습니다. vLLM Deployment는 새 Pod를 먼저 시작합니다. 실습에서 새 Pod가 `Running`이 됐을 때 기존 Pod는 여전히 `Terminating`이었습니다. 그래서 20단계에서는 두 롤아웃이 끝날 때까지 기다린 뒤 HTTP 200 응답을 확인하고 넘어갑니다.

스케줄러 로그에 `init OTel trace exporter`와 `type: otlp`가 표시되어 추적이 켜졌음을 확인할 수 있습니다.

### 하나로 모인 trace

![호출자의 span 00000000000000aa는 trace에 없습니다. 그 아래에 ingress와 gateway.request span 16개가 있습니다. ingress 아래에는 ExternalProcessor.Process span 16개와 router가 있고, router 아래에는 llm_request가 있습니다. 각 gateway.request 아래에는 gateway.request_orchestration이 하나씩 있습니다.](span-tree.svg)

세 프로그램의 추적을 모두 켠 상태에서 `traceparent`를 담아 요청을 보내면 span 51개가 하나의 trace에 모입니다(22단계). 프록시가 18개, 스케줄러가 32개(`gateway.request` 16개, `gateway.request_orchestration` 16개), vLLM이 1개(`llm_request`)를 보냅니다.

23단계에서 span의 부모 관계를 출력합니다. 두 가지를 눈여겨봅니다.

- `llm_request`의 부모는 `router`입니다. vLLM이 받은 `traceparent`에는 호출자 대신 프록시의 `router` span이 보낸 쪽으로 지정돼 있습니다. README는 Envoy가 요청을 vLLM으로 보낼 때 이 헤더를 바꾼다고 설명합니다.
- `gateway.request`와 `ingress`의 부모는 호출자가 지어낸 span입니다. 출력에는 `span 00000000000000aa, not in this trace`로 표시됩니다. `gateway.request`와 `ExternalProcessor.Process`는 같은 호출의 양쪽 기록이므로 부모와 자식으로 보일 법합니다. README는 스케줄러 소스를 근거로 실제 부모가 정해지는 방법을 설명합니다. 스케줄러는 Envoy가 호출할 때 넘겨준 요청 헤더에서 `traceparent`를 읽어 부모를 정합니다. 이때 `traceparent`는 여전히 호출자가 보낸 값입니다.

따라서 trace의 부모 관계만으로는 각 `gateway.request`가 어느 `ExternalProcessor.Process`에 대응하는지 알 수 없습니다. 시작 시점이 차례로 짝을 이루는 것이 유일한 단서입니다(25단계).

### 구간별 소요 시간 읽기

25단계의 트리와 26단계의 `llm_request` 속성을 보면 어느 구간에서 시간이 걸렸는지 알 수 있습니다. vLLM은 `--collect-detailed-traces all` 옵션에 따라 내부 처리 시간을 span의 속성으로 기록합니다. 아래는 실습에서 측정한 예입니다. 실행할 때마다 숫자는 달라집니다. README의 실행에서는 요청 전체에 925 ms가 걸렸습니다.

| 구간 | 소요 시간 | 확인할 항목 |
|------|-----------|-------------|
| 요청 전체 | 1450 ms | `ingress` |
| Pod를 호출하기 전까지의 프록시 처리와 스케줄러 호출 16번 | 77 ms | `router`의 시작 시점 |
| 프록시에서 vLLM까지 | 16 ms | `llm_request`의 시작 시점에서 `router`의 시작 시점을 뺀 값 |
| vLLM의 대기열에서 기다린 시간 | 0.4 ms | `gen_ai.latency.time_in_queue` |
| vLLM의 프롬프트 처리(토큰 6개) | 33 ms | `gen_ai.latency.time_in_model_prefill` |
| vLLM의 답변 생성(토큰 20개) | 1257 ms | `gen_ai.latency.time_in_model_decode` |

이 요청은 전체 시간의 십분의 구 가까이를 토큰 생성에 썼습니다. 이 수치로 어떤 개선이 효과가 있을지 판단할 수 있습니다. 대기 시간(`time_in_queue`)은 한 밀리초도 되지 않았습니다. 복제본을 두 개로 늘려도 이 요청은 빨라지지 않았을 것입니다. Pod가 바빠 요청이 대기하는 경우에는 같은 속성에서 그 시간을 확인할 수 있습니다.

`ExternalProcessor.Process` span의 지속 시간을 작업에 걸린 시간으로 볼 수 없습니다. 첫 span은 1432 ms로 요청 전체와 거의 같았습니다. 이 span은 요청을 처리하는 동안 연결이 열린 채로 유지된 시간을 보여 줍니다. 스케줄러가 실제로 작업한 시간은 `gateway.request_orchestration`에서 확인합니다.

### trace가 하나일 때와 두 개일 때

![왼쪽은 호출자가 traceparent를 보낸 경우입니다. span 51개가 trace 하나에 모입니다. 오른쪽은 traceparent가 없는 경우입니다. 프록시가 시작한 trace에 vLLM이 합류해 span 19개가 모입니다. 스케줄러는 span 32개가 담긴 별도의 trace를 시작합니다.](one-or-two-traces.svg)

28단계에서는 `traceparent` 없이 같은 요청을 보냅니다. 호출자가 trace ID를 주지 않았으므로 29단계에서 Tempo를 조회하면 새 trace 두 개가 나옵니다.

- **프록시의 trace**에는 span 19개가 있습니다. 프록시가 trace ID를 만들어 Pod에 전달하므로 앞서와 같이 `llm_request`가 이 trace에 들어갑니다.
- **스케줄러의 trace**에는 span 32개가 있습니다. 스케줄러는 요청 헤더에 `traceparent`가 없으면 자체 trace ID를 만듭니다. `gateway.request` 하나가 루트이고, 나머지 15개에는 부모로 `gateway.request`가 지정돼 있습니다(31단계). README는 첫 호출이 trace를 시작하고 이후 호출이 그 아래에 놓인다고 해석합니다.

두 trace는 같은 요청을 기록하지만 둘을 연결하는 정보는 없습니다. 이 구성에서 Gateway부터 스케줄러와 모델까지 하나의 trace로 보려면 호출자가 `traceparent`를 보내야 합니다.

### 요청 없이 생성되는 trace

32단계에서는 `Overall Loading`이라는 trace를 찾습니다. vLLM은 시작할 때 이 trace를 한 번 보내며, 시작 과정의 각 단계를 span으로 기록합니다. 실습에서 시작에 총 60.6초가 걸렸고, 그중 `Prepare model`에 49.4초가 걸렸습니다(README의 실행에서는 각각 45초와 33.5초). 이 단계 안에서 어떤 작업을 하는지는 trace와 README에 나오지 않습니다. Pod가 준비되기까지 오래 걸리면 이 trace를 먼저 살펴봅니다.

## 단계별로 보기

이 문서의 'N단계'는 run과 verify 블록 34개를 실행한 실습 단계입니다. README의 단계는 두 번째 열에 표시합니다.

| 실습 단계 | README 단계 | 클러스터에서 일어나는 일 | 확인할 항목 |
|-----------|-------------|---------------------------|-------------|
| 1단계 | 0단계 | 환경을 확인하고 `llmisvc-tracing` 네임스페이스를 만듭니다. | `reusing`이 표시되거나 새 클러스터가 생성됩니다. |
| 2~3단계 | 1단계 | LLMInferenceService를 만듭니다. vLLM과 스케줄러의 Pod 두 개가 시작됩니다. | 두 롤아웃이 끝나고 `condition met`가 표시됩니다. |
| 4~5단계 | 2단계 | `tracing` 네임스페이스에 Tempo와 Grafana를 각각 Pod 하나로 배포합니다. | Tempo가 `ready`로 응답합니다. |
| 6단계 | 3단계 | `kserve` 네임스페이스에 EnvoyProxy `tracing`을 만들고 Gateway에서 참조합니다. | 나중에 비교할 프록시 Pod 이름과 컨테이너 시작 시각을 기록합니다. |
| 7~10단계 | 3단계 | trace ID가 담긴 요청을 하나 보냅니다. 프록시는 span 18개를 보냅니다. | 경로 일치 조건 `16`개와 `18 spans in all` |
| 11단계 | 3단계 | 설정 적용 전후를 비교하기만 합니다. | `proxy Pod before`와 `proxy Pod now`에 같은 Pod가 표시됩니다. 컨테이너 시작 시각도 같습니다. |
| 12~15단계 | 3단계 | trace를 트리와 속성으로 살펴봅니다. | 일치 조건 16개와 호출 16번, vLLM Pod의 IP를 나타내는 `upstream_address` |
| 16~17단계 | 4단계 | 아직 설정을 적용하지 않습니다. 두 매니페스트의 차이와 클러스터 기본값을 확인합니다. | 새로 추가된 다섯 줄, `samplerArg`의 기본값 `0.05` |
| 18~20단계 | 4단계 | 추적 설정이 있는 매니페스트를 적용합니다. 스케줄러와 vLLM이 새 Pod에서 실행됩니다. | 새 실행 인수와 환경 변수, 롤아웃 후 HTTP 200 |
| 21~24단계 | 5단계 | trace ID가 담긴 요청을 하나 보냅니다. 세 프로그램이 span을 보냅니다. | `51 spans in all`, `llm_request <- router`, `gateway.request <- span ...aa` |
| 25~27단계 | 6단계 | 같은 trace에서 구간별 소요 시간을 읽기만 합니다. | `router`의 시작 시점, `gen_ai.latency` 속성 여섯 개 |
| 28~31단계 | 7단계 | `traceparent` 없이 요청을 하나 보냅니다. | trace ID 두 개, span 19개와 32개, `it is the root` |
| 32단계 | 8단계 | Tempo에서 시작 과정의 trace를 검색하기만 합니다. | `Overall Loading`과 시작 과정의 각 단계 |
| 33~34단계 | 9단계 | 클러스터 상태는 그대로입니다. Grafana의 Explore 화면 주소를 출력하고 Grafana의 데이터 소스를 통해 trace를 가져옵니다. | Grafana를 거쳐 다시 확인한 `51 spans in all`. 실습에서는 URL을 열지 않았으니 직접 열어 봅니다. |

정리 단계에서는 Gateway에서 `parametersRef`를 제거합니다. 이어서 EnvoyProxy, LLMInferenceService, 네임스페이스, Tempo와 Grafana를 삭제합니다.

## README에 나오지 않는 실습 관찰 결과

- 이번 실습에서는 README에 나온 수치보다 시간이 더 걸렸습니다. 추적한 요청에 1450 ms, Pod 시작에 60.6초가 걸렸습니다. README의 실행에서는 각각 925 ms와 45초였습니다. 실습에서 보낸 요청 다섯 개 중 Pod 교체 직후에 보낸 두 요청은 각각 1.58초와 1.48초로 더 오래 걸렸습니다. 두 번째가 추적한 요청입니다. 나머지 세 요청은 0.94초에서 1.19초 사이에 끝났습니다. 이 실습만으로는 실행한 머신 때문인지 요청을 보낸 시점 때문인지 알 수 없습니다. 두 실행 모두 답변 생성에 다른 구간보다 훨씬 오래 걸렸고 대기열은 비어 있었습니다.
- 스케줄러가 추적을 시작하면 로그에 `init OTel trace exporter`와 `type: otlp`가 표시됩니다.

## 이해한 내용 확인하기

1. Tempo에 span 18개가 담긴 trace가 있습니다. 모두 `kserve-ingress-gateway.kserve`에서 보냈습니다. 어느 프로그램의 추적이 켜져 있나요?

   <details><summary>정답</summary>
   Gateway의 프록시만 추적이 켜져 있습니다. `ingress`, `router`, `ExternalProcessor.Process` 16개가 모두 프록시에서 왔습니다. 스케줄러와 vLLM은 LLMInferenceService에 `spec.tracing`이 설정돼야 span을 보냅니다.
   </details>

2. 왜 `llm_request`는 `router` 아래에 있지만 `gateway.request`는 `ExternalProcessor.Process` 아래에 없나요?

   <details><summary>정답</summary>
   vLLM은 Envoy에서 요청을 받습니다. 이때 `traceparent`에서 보낸 쪽은 `router`입니다. 스케줄러는 Envoy가 넘겨준 요청 헤더의 `traceparent`를 읽습니다. 이 값은 여전히 호출자가 보낸 것이므로 스케줄러의 span은 `ingress`와 나란히 호출자의 span 아래에 놓입니다.
   </details>

3. `traceparent` 없이 요청하면 trace가 두 개 생깁니다. 각 trace에는 어떤 span이 들어가고, 두 trace는 어떻게 연결되나요?

   <details><summary>정답</summary>
   프록시의 trace에는 프록시의 span 18개와 `llm_request`가 들어갑니다(총 19개). 스케줄러의 trace에는 스케줄러의 span 32개가 들어갑니다. 두 trace를 연결하는 정보는 없습니다. 하나의 trace로 모으려면 호출자가 trace ID를 보내야 합니다.
   </details>

4. 요청에 1450 ms가 걸렸습니다. `time_in_queue`는 0.4 ms이고 `time_in_model_decode`는 1257 ms입니다. 복제본을 두 개로 늘리면 이 요청이 빨라질까요?

   <details><summary>정답</summary>
   빨라지지 않습니다. 이 요청은 Pod가 비기를 기다리지 않았고, 대부분의 시간을 토큰 생성에 썼습니다. 복제본을 두 개로 늘리면 `time_in_queue`가 긴 요청에 도움이 됩니다.
   </details>

5. `spec.tracing`이 담긴 매니페스트를 `kubectl apply`로 적용하면 잠시 요청이 실패합니다. 왜 그럴까요? Gateway의 추적을 켰을 때는 왜 실패하지 않았나요?

   <details><summary>정답</summary>
   스케줄러의 Deployment는 `Recreate` 전략을 사용합니다. 새 Pod를 시작하기 전에 기존 Pod를 종료하므로 한동안 Envoy의 문의에 응답할 스케줄러가 없습니다. Gateway의 프록시는 실행 중에 새 설정을 반영했습니다. 같은 Pod가 계속 실행됐고, 컨테이너 시작 시각도 그대로였습니다.
   </details>

llmisvc-tracing 튜토리얼을 KServe v0.20.0으로 2026-12-02에 실행한 결과를 바탕으로 작성했습니다.
