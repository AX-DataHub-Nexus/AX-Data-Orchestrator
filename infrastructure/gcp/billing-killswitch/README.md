# GCP 지출 차단 스위치 (ADR-0015 §8)

Google Cloud에는 지출 상한이 없다. 예산 알림은 메일만 보내고 과금을 막지 않는다.
이 함수는 예산 알림(Pub/Sub)을 받아 **비용이 0보다 커지면** 다음 두 가지를 자동으로 한다.

1. VM 네트워크에 우선순위 0 차단 방화벽 규칙 2개(들어오는 트래픽 전부, 나가는 트래픽 전부)를 넣는다.
   GCP 방화벽은 상태 저장형이다. 나가는 규칙만 막으면 들어온 연결에 대한 응답은 여전히 나간다. 그래서 두 방향을 다 막는다.
2. VM을 정지한다. 디스크는 그대로 남고, 아무것도 지우지 않는다.

**결제 사용 중지(billingAccountName="")는 자동으로 하지 않는다**(보안 검토 2026-12-28 C2).
Google은 결제가 없는 프로젝트의 리소스를 유예 기간 뒤 삭제할 수 있다고 경고한다(확인 필요). VM이 한 대뿐이라 DB와 백업 설정을 함께 잃는다.
결제 중지는 아래 §5의 **수동 최후 수단**이다.

앱 쪽 1차 차단은 `udcp/freetier.py`다. 무료 한도의 약 80%에서 R2 작업·송신·저장을 미리 거절한다.
이 스위치는 그 1차 차단을 빠져나간 비용을 막는 2차 차단이다.

## 0. 한계 (먼저 읽기)
- **예산 데이터는 늦게 온다.** 비용이 청구 데이터에 반영되기까지 수 시간에서 하루 이상 걸릴 수 있고, 알림은 하루에 여러 번 온다(확인 필요).
  그래서 이 스위치는 "0원 초과 즉시 정지"가 아니다. "과금이 보이면 정지"이며, 그 사이의 사용분(보통 수 센트 이하로 추정)은 청구될 수 있다.
- 정지된 VM에도 비용이 남을 수 있다.
  - 표준 영구 디스크 30GB: 무료 한도 안(확인 필요).
  - **고정(static) 외부 IP는 VM이 멈춰 있어도 과금될 수 있다**(시간당 약 $0.01, 월 약 $7, 확인 필요). 임시(ephemeral) IP를 쓰면 정지할 때 반납되어 과금되지 않는다. 다시 켤 때 새 IP로 DNS를 바꾼다.
  - 스냅샷, 머신 이미지, 다른 리전의 리소스는 이 함수가 건드리지 않는다. 만들지 않는다.
- 이 함수 자체도 무료 한도 안에 있어야 한다(전부 확인 필요).
  - Cloud Run functions 호출: 월 200만 회 무료. 알림은 하루 수십 회 이하다.
  - Pub/Sub: 월 10GB 무료. 알림 한 건은 1KB 미만이다.
  - Cloud Build(배포할 때만): 무료 빌드 시간 안.
  - Artifact Registry(함수 이미지): 0.5GB 무료. 배포는 한 번만 하고, 오래된 이미지는 지운다(§3의 정리 명령).
  - Eventarc의 Pub/Sub 트리거: 추가 요금 없음.

## 1. 준비 값 (사용자가 채운다. 비밀이 아니다)
아래 명령은 모두 **사용자가 직접** 실행한다. 에이전트는 상태를 바꾸는 gcloud 명령을 실행하지 않는다(AGENTS.md 규칙 3).
```bash
PROJECT_ID=ax-cdp-product      # 운영 프로젝트
BILLING_ACCOUNT=<결제 계정 ID, 예: 0X0X0X-0X0X0X-0X0X0X>
REGION=us-west1
ZONE=us-west1-b                # VM이 있는 영역
INSTANCE=<VM 이름>
NETWORK=default
gcloud config set project "$PROJECT_ID"
gcloud services enable cloudfunctions.googleapis.com run.googleapis.com cloudbuild.googleapis.com \
  eventarc.googleapis.com pubsub.googleapis.com billingbudgets.googleapis.com compute.googleapis.com artifactregistry.googleapis.com
```

## 2. 전용 서비스 계정과 최소 권한
VM의 서비스 계정과 **다른** 계정을 쓴다. 이 계정은 결제 권한을 갖지 않는다. VM 계정에도 결제 권한을 주지 않는다.
```bash
gcloud iam service-accounts create udcp-killswitch --display-name="budget kill switch"
SA=udcp-killswitch@$PROJECT_ID.iam.gserviceaccount.com

# 역할 두 개로 나눈다. VM 정지는 IAM 조건으로 이 VM 하나에만 준다(확인 필요: 조건식의 resource.name 형식).
gcloud iam roles create udcpKillswitchStop --project="$PROJECT_ID" --title="UDCP kill switch: stop VM" \
  --permissions=compute.instances.stop
gcloud iam roles create udcpKillswitchFirewall --project="$PROJECT_ID" --title="UDCP kill switch: deny rules" \
  --permissions=compute.firewalls.create,compute.networks.updatePolicy
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$SA" \
  --role="projects/$PROJECT_ID/roles/udcpKillswitchStop" \
  --condition="title=only-udcp-vm,expression=resource.name == 'projects/$PROJECT_ID/zones/$ZONE/instances/$INSTANCE'"
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$SA" \
  --role="projects/$PROJECT_ID/roles/udcpKillswitchFirewall"
```
- 역할이 더 넓은 `roles/compute.securityAdmin`이나 `roles/compute.instanceAdmin.v1`은 쓰지 않는다. 조회(get) 권한도 주지 않는다(함수가 쓰지 않는다).
- **VM의 서비스 계정과 기본 Compute 서비스 계정에는 `roles/pubsub.publisher`도 `roles/editor`도 주지 않는다.** VM을 장악한 사람이 가짜 예산 메시지로 함수를 부르거나(서비스 정지), Editor로 이 역할들을 바꿀 수 있기 때문이다. 확인: `gcloud projects get-iam-policy "$PROJECT_ID" --flatten=bindings --filter="bindings.role:(roles/editor OR roles/pubsub.publisher)"`
- 트리거(Eventarc)가 함수를 부를 때도 같은 계정을 쓴다. 이 계정에는 배포 뒤 `roles/run.invoker`를 준다(§3).
- 수동 결제 중지(§5)는 사람 계정으로 한다. 그 사람에게 결제 계정 관리자 권한이 필요하다(확인 필요).

## 3. 토픽, 함수 배포
```bash
gcloud pubsub topics create udcp-billing

cd infrastructure/gcp/billing-killswitch
gcloud functions deploy udcp-killswitch --gen2 --region="$REGION" --runtime=python312 \
  --source=. --entry-point=stop_spending --trigger-topic=udcp-billing \
  --service-account="$SA" --trigger-service-account="$SA" \
  --memory=256Mi --max-instances=1 --retry --no-allow-unauthenticated \
  --set-env-vars=PROJECT_ID="$PROJECT_ID",ZONE="$ZONE",INSTANCE="$INSTANCE",NETWORK="$NETWORK"
gcloud run services add-iam-policy-binding udcp-killswitch --region="$REGION" \
  --member="serviceAccount:$SA" --role=roles/run.invoker

# 함수 이미지 저장소(gcf-artifacts)를 무료 0.5GB 안에 두기: 최신 1개만 남긴다(확인 필요)
gcloud artifacts repositories list --location="$REGION"
```
배포 전 로컬 점검(네트워크 없음): `python main.py` → `killswitch self-check: PASS`
(functions-framework, google-auth가 설치된 가상환경에서 실행한다.)

## 4. 예산 (금액 최소, 100% 기준, Pub/Sub 연결)
```bash
gcloud billing budgets create --billing-account="$BILLING_ACCOUNT" \
  --display-name="udcp-zero" --budget-amount=0.01USD \
  --threshold-rule=percent=1.0 \
  --filter-projects="projects/$PROJECT_ID" \
  --credit-types-treatment=include-specified-credits --credit-types=FREE_TIER,DISCOUNT \
  --notifications-rule-pubsub-topic="projects/$PROJECT_ID/topics/udcp-billing"
```
- 결제 계정 통화가 원화(KRW)면 금액을 해당 통화로 쓴다(예: `--budget-amount=10KRW`, 확인 필요). 통화가 맞지 않으면 명령이 실패한다.
- **[확인 필요] 크레딧 처리**: `exclude-all-credits`는 쓰지 않는다. 그 값에서 `costAmount`는 크레딧을 빼기 전 금액이라, 무료 e2-micro 사용도 비용으로 보여 VM이 멈출 수 있다.
  - 무료 한도 크레딧(`FREE_TIER`)과 지속 사용 할인(`DISCOUNT`)만 빼고, 무료 체험 크레딧(`PROMOTION`)은 빼지 않는다. 그래야 체험 크레딧으로 메워지는 실제 사용은 비용으로 잡힌다.
  - 첫 달에 콘솔 결제 보고서에서 e2-micro 사용분이 무료 한도 크레딧으로 0이 되는지 확인한 뒤 이 표시를 지운다.
- 함수는 임계값과 상관없이 알림의 `costAmount > 0`을 보고 동작한다. 임계값은 메일 알림용이다.
- 예산을 Pub/Sub에 연결하면 결제 서비스가 토픽에 게시할 권한을 받는다(콘솔에서는 자동, 확인 필요).

### 동작 확인 (실제로 VM이 멈춘다: 운영 전, 사용자 승인 뒤에만)
```bash
gcloud pubsub topics publish udcp-billing --message='{"budgetDisplayName":"test","costAmount":0.02,"budgetAmount":0.01,"currencyCode":"USD"}'
gcloud functions logs read udcp-killswitch --gen2 --region="$REGION" --limit=20
```
확인할 것: 방화벽 규칙 2개가 생기고 VM이 `TERMINATED` 상태가 된다. 함수 로그와 VM 상태를 보기 전에는 이 기능이 동작한다고 기록하지 않는다(AGENTS.md 규칙 1).

## 5. 멈춘 뒤 (사람이 한다)
1. 콘솔 결제 보고서에서 무엇이 비용을 만들었는지 본다. `python -m udcp.admin usage` 기록과 비교한다(VM이 멈춰 있으므로 마지막 지표·로그로).
2. 원인을 없앤 뒤 다시 연다. 순서를 지킨다. 같은 달의 다음 알림이 VM을 다시 멈추지 않게 지금까지의 비용을 먼저 승인한다.
   - `gcloud functions deploy udcp-killswitch --gen2 --region="$REGION" --update-env-vars=ACK_COST=<결제 보고서의 이번 달 비용>`
     (이 금액 이하의 알림은 무시한다. 다음 달 1일 이후 `ACK_COST=0`으로 되돌린다.)
   - `gcloud compute firewall-rules delete udcp-killswitch-deny-ingress udcp-killswitch-deny-egress`
   - `gcloud compute instances start "$INSTANCE" --zone="$ZONE"`
   - VM이 뜬 뒤 `python -m udcp.admin usage`와 `/api/v1/status`를 확인한다.
3. **최후 수단: 결제 사용 중지.** 비용이 계속 늘어나는데 VM 정지로 멈추지 않을 때만 한다(예: 다른 리소스, 고정 IP).
   - 먼저 최신 백업이 R2에 있고 `make restore-check`가 PASS인지 확인한다. 결제가 없는 프로젝트의 리소스는 지워질 수 있다(확인 필요).
   - 명령: `gcloud billing projects unlink "$PROJECT_ID"`
