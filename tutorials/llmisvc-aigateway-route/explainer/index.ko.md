<!-- tut-explainer source=README.md sha=0 by=codex reviewed=no -->
# 요청 수만이 아니라 토큰도 세기 - AIGatewayRoute로 토큰 한도 걸기: 동작 원리

## 한눈에 보기

![요청은 Envoy 프록시에서 API 키 검사와 호출량 제한 검사를 통과한 뒤 스케줄러가 고른 vLLM Pod로 전달됩니다. 응답이 돌아오면 ai-gateway-extproc sidecar가 usage.total_tokens를 읽습니다. 프록시가 이 값을 envoy-ratelimit에 전달하면, envoy-ratelimit는 Redis에 있는 해당 등급의 토큰 카운터에 값을 더합니다.](token-flow.svg)

요청 수 한도는 요청이 들어올 때 확인합니다. 응답에 사용할 토큰 수는 모델이 응답을 생성해야 알 수 있습니다. 그래서 요청이 들어올 때는 토큰이 남아 있는지만 확인합니다. 응답을 보낸 뒤에는 Gateway 프록시의 sidecar가 응답에서 읽은 토큰 수만큼 차감합니다. 이 튜토리얼에서는 **AIGatewayRoute**를 만들어 sidecar를 추가하고, LLMInferenceService가 이 route를 사용하도록 바꿉니다. 그런 다음 한 등급의 토큰 한도가 소진되는 과정을 살펴봅니다.

## 배울 내용

- 똑같이 요청 1건으로 집계되어도 각각 토큰 3개와 52개를 사용할 수 있습니다(5~6단계).
- AIGatewayRoute를 만들면 Gateway의 프록시 Pod에 LLM 응답을 읽는 세 번째 컨테이너가 추가됩니다(11~13단계).
- 서비스는 별도로 생성된 route를 사용할 수 있습니다. 서비스 URL이 바뀌고 기존 route가 삭제됩니다. 정책은 새 route에 다시 연결해야 합니다(14~24단계).
- 토큰은 응답을 보낸 뒤 차감합니다. 한도를 넘기는 요청까지는 응답을 받습니다(25~30단계).
- 한 등급에 두 한도를 적용하면 어느 쪽이든 먼저 소진되는 시점부터 요청이 거부됩니다(31~34단계).

## 구성 요소와 동작 원리

### Gateway가 자체적으로 토큰을 셀 수 없는 이유

요청에 사용한 토큰 수는 응답 본문의 `"usage": {"total_tokens": 52}`에 있습니다. HTTP 프록시는 경로와 헤더를 기준으로 요청을 전달하며, 일반적으로 본문을 읽지 않습니다. 실습 6단계에서 `Hi`를 보낸 요청은 `tokens=3`, 긴 프롬프트를 보낸 요청은 `tokens=52`를 반환했습니다. 당시 Gateway에서는 이 값을 읽는 구성 요소가 없었습니다.

이 클러스터에서는 두 컨트롤러가 Gateway를 구성합니다. **Envoy Gateway**(`envoy-gateway-system`의 `envoy-gateway`)는 Gateway, HTTPRoute, 정책을 Envoy 프록시 설정으로 변환합니다. **Envoy AI Gateway**(`envoy-ai-gateway-system`의 `ai-gateway-controller`)는 LLM 트래픽에 필요한 기능을 추가합니다. AIGatewayRoute는 Envoy AI Gateway가 처리합니다.

### AIGatewayRoute를 만들면 달라지는 점

12단계 전에는 Gateway의 프록시 Pod에 `envoy`와 `shutdown-manager` 컨테이너가 있었습니다. `shutdown-manager`는 Pod가 종료되기 전에 Envoy가 열려 있는 연결을 마무리하도록 돕는 Envoy Gateway의 보조 컨테이너입니다(11단계). 12단계 뒤에는 이름이 다른 Pod에 세 번째 컨테이너인 `ai-gateway-extproc`가 있었습니다(13단계). 기존 Pod가 새 Pod로 교체된 것입니다.

추가 확인에서 이 컨테이너의 다음 동작과 설정을 확인했습니다.

- 이미지는 `docker.io/envoyproxy/ai-gateway-extproc:v1.0.0`입니다. `restartPolicy: Always`가 지정된 초기화 컨테이너입니다. Kubernetes는 이 컨테이너를 다른 컨테이너보다 먼저 시작하고, 이후에도 함께 실행합니다. 이런 컨테이너를 *sidecar*라고 합니다.
- CPU나 메모리 요청 값이 없어 노드가 추가로 예약할 리소스는 없습니다.
- `envoy`와 디렉터리(`/etc/ai-gateway-extproc-uds`)를 공유하고, 그곳의 Unix 소켓에서 연결을 기다립니다. 로그에는 `unix:///etc/ai-gateway-extproc-uds/run.sock`으로 표시됩니다. Envoy는 이 소켓으로 통신합니다. Envoy는 요청과 응답이 지나갈 때 이를 전달받는 보조 구성 요소를 *외부 처리기*라고 부릅니다.
- 로그에는 처리할 수 있는 경로마다 "Registering processor" 줄이 하나씩 있습니다. `/v1/chat/completions`, `/v1/completions`, `/v1/embeddings`, `/v1/responses`, `/v1/models`, `/anthropic/v1/messages` 외에 다섯 개가 더 있습니다. 22단계에서 사용한 이전 URL `/<namespace>/<name>/v1/completions`은 목록에 없었고, 요청은 본문에 `unsupported path: ...`가 담긴 404 응답을 받았습니다. sidecar가 이 응답을 직접 작성합니다. 해당 경로에 등록된 프로세서가 없으면 404 상태 코드와 함께 이 본문을 그대로 반환합니다(Envoy AI Gateway v1.0.0 소스, `internal/extproc/server.go`). 실습에서는 응답 본문과 경로 목록을 확인했고, 응답을 보낸 주체는 소스에서 확인했습니다.

컨트롤러는 AIGatewayRoute와 같은 이름의 HTTPRoute `demo-model-ai-route`와, 그 규칙에서 참조하는 HTTPRouteFilter 두 개도 만들었습니다. HTTPRoute의 두 규칙은 모두 경로 접두사 `/`에 일치합니다. 첫 번째 규칙은 요청을 InferencePool로 보냅니다. 두 번째 규칙은 `route-not-found`이며, 백엔드 없이 응답을 작성하는 필터만 사용합니다. 앞선 규칙에 일치하지 않는 요청은 이 규칙이 처리합니다. 여기서는 첫 번째 규칙의 조건이 경로 접두사뿐이어서 모든 요청이 첫 번째 규칙에 일치합니다.

이 변경은 공유 Gateway에도 영향을 줍니다. AIGatewayRoute를 만들 때 Gateway의 유일한 프록시 Pod가 교체됐습니다. README에 따르면 AIGatewayRoute를 삭제할 때도 프록시가 한 번 더 교체됩니다. 실습의 정리 단계에서는 AIGatewayRoute를 삭제하고 프록시 Deployment의 롤아웃이 끝날 때까지 기다렸습니다. 정리 후의 Pod와 두 번째 AIGatewayRoute를 추가했을 때의 동작은 확인하지 않았습니다. 교체 중에 처리하던 요청이 끝까지 완료되는지도 측정하지 않았습니다.

### 서비스 하나에 route가 두 개였다가 다시 하나가 되기까지

![세 단계로 바뀝니다. 처음에는 KServe가 만든 demo-model-kserve-route만 있고, /namespace/name에서 요청을 받습니다. AIGatewayRoute를 만들면 Gateway 루트에 두 번째 route인 demo-model-ai-route가 생기며, 키 없이도 응답합니다. 서비스가 이 route를 참조하면 KServe가 만든 route가 삭제되고 이전 URL은 404를 반환합니다. SecurityPolicy와 BackendTrafficPolicy는 demo-model-ai-route에 연결됩니다.](two-doors.svg)

12단계가 끝난 뒤 네임스페이스에 HTTPRoute 두 개가 있었습니다(14단계). 새 route와 KServe가 만든 route의 추론 경로는 같은 InferencePool을 백엔드로 지정합니다. 따라서 둘 다 같은 vLLM Pod로 이어집니다. 이때 Gateway 루트에서는 키 없이도 모델을 호출할 수 있었습니다(16단계, `200`, `tokens=52`). 실습에서는 두 route가 함께 있는 동안 이전 URL로 요청을 보내지 않았습니다.

19단계에서 LLMInferenceService의 두 필드를 변경합니다.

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

`route.http.refs`를 지정하면 서비스는 이미 만들어진 route를 사용합니다. `llmisvc-controller-manager`가 이 설정을 반영한 결과를 20단계와 이어진 추가 확인에서 볼 수 있었습니다.

- `demo-model-kserve-route`가 삭제되어 HTTPRoute가 하나만 남았습니다.
- `status.url`이 Gateway의 루트로 바뀌었습니다(예를 들어 `http://172.18.0.5/`).
- `HTTPRoutesReady`, `InferencePoolReady`, `Ready`를 포함한 모든 상태 조건이 `True`였습니다. `gateway: {}`일 때는 없었던 `GatewaysReady` 조건도 추가됐습니다.
- 서비스의 Pod 두 개는 시작 시각이 그대로였습니다(21단계).

`gateway.refs`도 함께 지정해야 합니다. 자체 route와 관리형 Gateway를 함께 쓰도록 설정하면 어드미션 웹훅이 서비스를 거부합니다. 18단계에서 이 메시지를 확인할 수 있습니다("custom
HTTP routes ... cannot be used with a managed gateway").

정책은 이름으로 연결할 route를 지정합니다. 이 튜토리얼의 SecurityPolicy와 BackendTrafficPolicy는 `targetRefs`에 `kind: HTTPRoute, name:
demo-model-ai-route`를 지정합니다. 새 route에는 정책을 별도로 연결해야 합니다. 23단계에서 API 키 검사를 연결하기 전까지는 새 route가 키 없이도 응답했습니다.

### 응답을 보낸 뒤 토큰 차감하기

BackendTrafficPolicy에는 규칙이 여섯 개 있습니다. 앞의 세 규칙은 요청 수 한도입니다. 뒤의 세 규칙에는 `cost`가 있습니다.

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

차감 시점은 두 가지입니다. 요청이 들어올 때는 0개를 차감합니다. 프록시는 호출량 제한 서비스에 한도가 이미 소진됐는지만 확인합니다. 응답을 보낸 뒤에는 해당 요청의 메타데이터에 있는 `llm_total_token` 값만큼 차감합니다. 이 값은 sidecar가 `usage.total_tokens`에서 읽은 토큰 수입니다. `llm_total_token`이라는 이름은 AIGatewayRoute의 `llmRequestCosts`에서 정합니다. 정책에서는 같은 이름을 사용하면 됩니다.

![각각 토큰 52개를 사용하는 요청 여덟 건을 보냈을 때 bronze 등급의 토큰 카운터를 보여 주는 막대그래프입니다. 카운터는 52, 104, 156, 208, 260으로 올라갑니다. 여섯 번째 요청 후에는 312가 되어 한도인 300을 넘습니다. 첫 번째부터 여섯 번째까지는 200 응답을 받습니다. 일곱 번째와 여덟 번째는 429 응답을 받고 토큰 카운터는 그대로입니다.](token-budget.svg)

27단계 출력에서 그림과 같은 결과를 확인합니다. `tokens=52`가 여섯 번 나오고, 이어서 `429`가 두 번 나옵니다. 29단계에서는 Redis에서 카운터를 읽습니다. bronze 등급의 토큰 카운터는 52의 정확히 여섯 배인 `312`였습니다. 요청 카운터는 `9`였습니다. 거부된 요청까지 포함해 반복문에서 보낸 여덟 건과 확인용 요청 한 건을 합한 값입니다.

호출량 제한 서비스는 `envoy-ratelimit`입니다. Envoy Gateway는 Redis 주소가 설정되면 이 Deployment를 만듭니다. 로그에는 서비스에 필요한 두 연결이 나옵니다. Envoy Gateway에서 규칙을 받아오고("Dialing xDS
Management Server: 'envoy-gateway:18001'"), Redis에 카운터를 저장합니다("connecting to redis on redis.redis-system.svc.cluster.local:6379").

### 호출자가 헤더에서 확인할 수 있는 정보

BackendTrafficPolicy를 연결한 뒤인 26단계부터 API 키가 있는 요청에는 200과 429 응답 모두 `x-ratelimit-limit`과 `x-ratelimit-remaining` 헤더가 포함됐습니다. `x-ratelimit-limit`의 목록에는 해당 등급의 두 한도가 모두 표시됩니다. 첫 번째 숫자와 `x-ratelimit-remaining`은 남은 양이 가장 적은 한도만 나타냅니다. 남은 요청 수와 토큰 수는 단위 구분 없이 숫자만 비교합니다.

| 단계 | 요청 | `x-ratelimit-limit` | `x-ratelimit-remaining` |
|---|---|---|---|
| 26 | gold, 짧은 프롬프트 | `100, 100;w=60, 5000;w=60` | 99 |
| 27 | bronze, 긴 프롬프트, 첫 번째 | `10, 10;w=60, 300;w=60` | 9 |
| 27 | bronze, 긴 프롬프트, 여섯 번째 | `10, 10;w=60, 300;w=60` | 4 |
| 27 | bronze, 긴 프롬프트, 일곱 번째(429) | `300, 10;w=60, 300;w=60` | 0 |
| 33 | bronze, 짧은 프롬프트, 열 번째(429) | `10, 10;w=60, 300;w=60` | 0 |

긴 프롬프트를 담은 여섯 번째 요청이 들어왔을 때 토큰은 40개, 요청은 4건이 남아 있었습니다. 4가 더 작으므로 헤더에는 요청 수 한도가 표시됐습니다. 다음 응답에서는 남은 토큰 수가 0이어서 헤더가 토큰 한도를 표시했습니다. 그전까지 헤더에서 남은 토큰 수는 확인할 수 없었습니다. 한도는 등급별로 공유하므로 그전에 남은 토큰 수를 알려면 키를 사용하는 호출자들이 받은 모든 응답의 `usage.total_tokens`를 합산해야 합니다.

## 단계별로 보기

| README 단계 | 실습 단계 | 클러스터에서 일어나는 일 | 확인할 항목 |
|---|---|---|---|
| 0단계 환경 준비 | 1단계 | llmisvc 컨트롤러, Envoy Gateway, Envoy AI Gateway가 설치된 Kind 클러스터를 준비합니다. | `envoy-ai-gateway-system`에서 `ai-gateway-controller`가 실행됩니다. |
| 1단계 LLMInferenceService 배포 | 2~3단계 | LLMInferenceService `demo-model`과 HTTPRoute, InferencePool, Pod 두 개가 생성됩니다. | 매니페스트의 `router: {route: {}, gateway: {}}` |
| 2단계 요청마다 다른 처리 비용 | 4~6단계 | KServe가 만든 route로 두 요청을 보냅니다. | `tokens=3`과 `tokens=52` |
| 3단계 API 키와 호출량 제한 서비스 | 7~10단계 | Secret 세 개와 Redis를 구성하고 `envoy-ratelimit`가 생성됩니다. | ConfigMap의 `rateLimit`에 설정된 `type: Redis` |
| 4단계 AIGatewayRoute 생성 | 11~16단계 | 프록시 Pod가 sidecar가 있는 Pod로 교체되고 두 번째 HTTPRoute가 생성됩니다. | 컨테이너 이름 세 개, Gateway 루트에서 키 없이 받은 `200` |
| 5단계 서비스에 새 route 연결 | 17~22단계 | KServe가 만든 route가 삭제되고 서비스 URL이 Gateway 루트로 바뀝니다. | 웹훅 메시지, `status.url`, Pod 시작 시각, 이전 URL의 `404` |
| 6단계 API 키 검사 | 23~24단계 | 새 route에 SecurityPolicy를 연결합니다. | 키 없이 `401`, gold 키로 `200` |
| 7단계 등급마다 두 가지 한도 설정 | 25~26단계 | 규칙 여섯 개가 있는 BackendTrafficPolicy를 연결합니다. | `x-ratelimit-limit`에 표시되는 두 한도 |
| 8단계 토큰 한도 먼저 소진하기 | 27~31단계 | 응답 여섯 건이 성공한 뒤 429가 반환됩니다. Redis에서 카운터를 읽습니다. | 토큰 카운터 `312`, 헤더의 첫 번째 숫자가 300으로 바뀜 |
| 9단계 요청 수 한도 먼저 소진하기 | 32~34단계 | 새 1분 구간에 짧은 프롬프트를 보냅니다. | 429 응답에서 헤더의 첫 번째 숫자가 10 |

## README에 나오지 않는 실습 관찰 결과

- sidecar는 채팅 완성, 임베딩, Anthropic 형식의 메시지 등을 포함해 경로 열한 개를 등록합니다. 로그에서 확인할 수 있습니다. 튜토리얼에서는 그중 `/v1/completions`를 사용합니다.
- sidecar는 설정 파일(`/etc/filter-config/filter-config.yaml`)을 읽고 변경을 감시합니다. 로그에 "start watching the config file ... interval=5s"가 있고, 시작 후 15초 동안 "loading a
  new config" 줄이 네 번 나옵니다. 실습에서는 프록시가 실행되는 동안 AIGatewayRoute를 바꾸지 않았으므로 변경 시 동작은 확인하지 않았습니다.
- Envoy는 sidecar를 호출할 때와 같은 방식으로 스케줄러에 문의합니다. `ai-gateway-controller`의 로그에는 `demo-model-inference-pool`에 대한 "adding inference pool ext proc filter" 줄이 나옵니다. Envoy는 또 다른 외부 처리기인 EPP에 어느 Pod를 사용할지 묻습니다. 요청 자체는 Envoy에서 vLLM Pod로 직접 전달됩니다. vLLM 로그에는 프록시 Pod 주소에서 들어온 `POST /v1/completions`가 표시됩니다.
- 두 정책의 상태에는 상위 리소스로 Gateway가 표시되고, 상태 조건에 `Accepted`가 있습니다. README에서는 이 조건만 확인합니다.

## 이해한 내용 확인하기

1. bronze 등급의 한도는 분당 토큰 300개입니다. 어떻게 312개를 사용했을까요?
<details><summary>정답</summary>토큰은 응답을 보낸 뒤 차감합니다. 여섯 번째 요청이 들어왔을 때는 토큰이 40개 남아 있어 통과했습니다. 그 응답에 52개를 사용했습니다. 한도가 소진된 상태는 그다음 요청부터 확인됐습니다.</details>

2. 12단계 뒤에는 API 키 없이도 Gateway 루트에서 모델의 응답을 받았습니다. 문제가 있었을까요?
<details><summary>정답</summary>정상 동작입니다. 정책은 이름으로 지정한 route에 연결됩니다. 새 route <code>demo-model-ai-route</code>에는 아직 SecurityPolicy가 없었습니다. 23단계에서 정책을 연결했습니다. 모델에 route를 추가할 때는 새 route에도 정책을 연결해야 합니다.</details>

3. 어느 구성 요소가 <code>usage.total_tokens</code>를 읽고, 어느 구성 요소가 그 값을 카운터에 더하나요?
<details><summary>정답</summary>프록시 Pod의 <code>ai-gateway-extproc</code> sidecar가 값을 읽어 해당 요청의 <code>llm_total_token</code>으로 저장합니다. 프록시가 이 값을 <code>envoy-ratelimit</code>에 전달하면, <code>envoy-ratelimit</code>가 Redis의 카운터에 더합니다. 호출량 제한 서비스는 응답을 직접 읽지 않습니다.</details>

4. bronze 등급의 호출자가 429 응답과 <code>x-ratelimit-limit: 10, 10;w=60, 300;w=60</code> 헤더를 받았습니다. 어느 한도가 소진됐나요?
<details><summary>정답</summary>요청 수 한도입니다. 첫 번째 숫자는 남은 양이 가장 적은 쪽의 한도이며, <code>x-ratelimit-remaining</code>은 0입니다. 27단계에서 토큰 한도가 소진됐을 때는 첫 번째 숫자가 300이었습니다.</details>

5. 서비스에 새 route를 연결할 때 왜 <code>gateway.refs</code>도 지정해야 하나요?
<details><summary>정답</summary>자체 route를 지정하고 Gateway 선택을 KServe에 맡기면(<code>gateway: {}</code>) 어드미션 웹훅이 서비스를 거부합니다. 18단계에서 이 메시지를 확인할 수 있습니다. 자체 route를 쓰는 서비스는 사용할 Gateway도 지정합니다.</details>

Based on a run of llmisvc-aigateway-route with KServe v0.20.0 on 2026-11-30.
