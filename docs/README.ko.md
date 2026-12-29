# Nexus 문서

[English](README.md) | **한국어** | [日本語](README.ja.md) | [简体中文](README.zh-CN.md)

docs 폴더의 목차입니다. 상세 설계 문서는 원래 작성한 언어(대부분 한국어)로 두고, README만 번역합니다. [프로젝트 README](../README.ko.md)로 돌아가기.

## 먼저 볼 문서

- [architecture/roadmap.md](architecture/roadmap.md): 단계, 범위, 완료 현황
- [context/progress.md](context/progress.md): 날짜별 작업 기록
- [../AGENTS.md](../AGENTS.md): 에이전트와 기여자 규칙

## architecture/ (설계)

| 문서 | 내용 |
|---|---|
| [00-gap-analysis-and-critical-review.md](architecture/00-gap-analysis-and-critical-review.md) | 현황, 목표 대비 차이, 지시서 비판적 검토 |
| [01-system-architecture.md](architecture/01-system-architecture.md) | 전체 아키텍처, 계층별 책임, 서비스 간 통신 |
| [04-state-machines.md](architecture/04-state-machines.md) | 상태 머신과 전이표 |
| [05-error-model.md](architecture/05-error-model.md) | 오류 코드 체계와 예외 처리 |
| [07-adapter-interface.md](architecture/07-adapter-interface.md) | Connector·엔진 어댑터 인터페이스 |
| [10-ai-provider-capability-matrix.md](architecture/10-ai-provider-capability-matrix.md) | AI 제공자별 실제 지원 범위 |
| [11-multi-ai-orchestration.md](architecture/11-multi-ai-orchestration.md) | 멀티 AI 에이전트 오케스트레이션 |
| [12-data-assistant-flow.md](architecture/12-data-assistant-flow.md) | 데이터 비서 흐름: 니즈, 리서치, 연결, 데이터셋, 방향 제안 |
| [13-five-modules.md](architecture/13-five-modules.md) | 다섯 모듈: 첫 버전 범위, 위험, 무료 플랜 실현 가능성(제안) |
| [roadmap.md](architecture/roadmap.md) | 단계별 로드맵 |
| [test-plan.md](architecture/test-plan.md) | 테스트 계획과 완료 기준 |

## adr/ (아키텍처 결정 기록)

| ADR | 결정 |
|---|---|
| [ADR-0002](adr/ADR-0002-backend-runtime.md) | 백엔드 런타임: Python FastAPI |
| [ADR-0003](adr/ADR-0003-modular-monolith.md) | 모듈러 모놀리스 |
| [ADR-0004](adr/ADR-0004-object-storage.md) | 객체 저장소 |
| [ADR-0005](adr/ADR-0005-external-engines-scope.md) | 외부 엔진 범위 |
| [ADR-0006](adr/ADR-0006-state-and-events.md) | 상태 SoT와 이벤트 |
| [ADR-0007](adr/ADR-0007-multi-tenancy.md) | 멀티 테넌시: 메타데이터는 RLS, 데이터는 테넌트별 스키마 |
| [ADR-0008](adr/ADR-0008-product-scope.md) | 제품 범위 |
| [ADR-0009](adr/ADR-0009-drop-airbyte.md) | Airbyte 제외 |
| [ADR-0010](adr/ADR-0010-auth-mfa-sessions.md) | 로그인, 2단계 인증, 세션 정책 |
| [ADR-0011](adr/ADR-0011-internal-db-and-source-coverage.md) | 내부 DB 선택과 데이터 소스 범위 |
| [ADR-0012](adr/ADR-0012-free-tier-operations.md) | 무료 기준 운영: 네트워크, 배포, 백업, 알림, KMS |
| [ADR-0013](adr/ADR-0013-internal-model-growth.md) | 내부 모델 성장 루프(철회, 기록용) |
| [ADR-0014](adr/ADR-0014-credit-billing.md) | 구독 대신 크레딧 충전 |
| [ADR-0015](adr/ADR-0015-free-split-hosting.md) | GCP e2-micro 무료 분산 호스팅(ADR-0016으로 대체, 파일 삭제) |
| [ADR-0016](adr/ADR-0016-no-card-hosting.md) | 카드 없는 호스팅: Cloudflare Pages, Render, Neon, R2(작성 중) |
| [ADR-0019](adr/ADR-0019-ontology-manager.md) | 온톨로지 관리자(제안) |

## database/

- [erd.md](database/erd.md): ERD 초안

## operations/

| 문서 | 내용 |
|---|---|
| [deploy.md](operations/deploy.md) | Cloudflare Pages + Render + Neon + R2 운영 배포(ADR-0016) |
| [infrastructure.md](operations/infrastructure.md) | Docker Compose 인프라 구성 |
| [retry-recovery.md](operations/retry-recovery.md) | 재시도와 장애 복구 정책 |
| [live-verification.md](operations/live-verification.md) | 실제 계정·키가 있어야 확인할 수 있는 항목 |

## security/

- [security-architecture.md](security/security-architecture.md): 보안·권한 아키텍처

## reviews/

| 문서 | 내용 |
|---|---|
| [2026-12-16-critical-review.md](reviews/2026-12-16-critical-review.md) | 비판적 점검 |
| [2026-12-27-role-review.md](reviews/2026-12-27-role-review.md) | 역할별 리뷰와 합의한 결정 |
| [2026-12-28-adr-0015-security-review.md](reviews/2026-12-28-adr-0015-security-review.md) | ADR-0015 보안 검토 |

## 제품·디자인(저장소 루트)

- [../PRODUCT.md](../PRODUCT.md): 제품 정의
- [../DESIGN.md](../DESIGN.md): 시각 디자인 시스템
