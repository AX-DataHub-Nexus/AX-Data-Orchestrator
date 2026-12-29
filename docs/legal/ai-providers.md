# 무료 AI 공급자 약관 확인표

`free:auto`(`apps/api-server/udcp/freechain.py`)가 부르는 공급자의 공식 문서만 읽고 정리했다. 모든 출처를 읽은 날: **2026-12-29**. 법률 검토가 아니며, 문서에서 찾지 못한 것은 "확인 불가"로 적는다. 운영자 계정의 실제 설정값은 확인하지 않았다.

| 공급자 | 법인·국가 | 처리·저장 위치 | 무료 등급 입력·출력의 학습·개선 이용 | 보관 기간 | 무료 등급 이용 제한 |
|---|---|---|---|---|---|
| Groq | Groq LLC, 미국 (EEA·스위스는 Groq UK Limited, 사우디는 Groq Limited) [G1] | 보관할 때는 미국 GCP [G2]. 추론 위치: 확인 불가 | **아니요**. 고객이 허락하지 않으면 학습·미세조정에 쓰지 않음 [G1] | 추론은 기본 미보관. 장애·악용 조사 때 최대 30일. Data Controls에서 Zero Data Retention을 켜면 끔 [G2] | 소비자용(consumer use) 아님, 재판매 금지. 고객 앱으로 최종 이용자에게 제공은 허용 [G1]. 무료 플랜의 운영 이용 금지 조항은 찾지 못함 |
| Cerebras | Cerebras Systems Inc., 미국 [C1] | 미국과 그 밖의 나라 [C2] | **아니요**. Service Content를 학습·미세조정에 쓸 권리가 없음 [C1]. 무료 체험만 따로 적은 문장은 없음 | 추론 입력·출력을 보관하지 않음 [C2] | **상시 무료 등급 없음**: 결제 수단 등록 뒤 $5 크레딧, 30일 뒤 만료, 이후 API 중단 [C3] |
| OpenRouter | OpenRouter, Inc., 미국 [O1] | 미국 등 [O2]. `:free` 모델 제공사의 국가는 모델마다 다름 | OpenRouter 자체는 **아니요**(입력·출력 이용은 직접 켤 때만) [O2][O3]. 모델 제공사는 **설정에 따라 예**: 계정 Privacy settings에 유료·무료 모델별로 "학습할 수 있는 제공사로 보내기" 설정이 따로 있고, 끄면 학습하는 제공사로 보내지 않음 [O4] | OpenRouter는 기본 미보관(CSAM 의심 등 예외) [O3]. 모델 제공사: 제공사마다 다름 | API 재판매 금지 [O1]. 무료 모델은 "usually not suitable for production use", 하루 50회(크레딧 10 이상 구매 시 1,000회) [O5] |
| Mistral | Mistral AI, 프랑스 [M1] | 데이터는 기본 EU [M2]. `api.mistral.ai`는 추론 위치를 약속하지 않음 [M3] | **예, 거부 가능**. Free mode는 학습에 쓸 수 있음 [M4]. Admin panel > Privacy > "Anonymous improvement data" 토글을 끔 [M5]. Labs·Preview 모델에는 거부가 적용되지 않음 [M1] | 생성 뒤 30일(악용 감시) [M6]. 학습에 쓴 내용: 확인 불가 | 평가·시제품용 한도. **API는 종량제(pay-as-you-go)가 필요**하고 주요 채팅 모델의 Free mode 한도는 0 [M7][M8] |
| Google (Gemini API) | Google LLC, 미국 [L2]. Gemini 추가 약관에는 법인명이 따로 없음 | Google이 시설을 둔 어느 나라든 가능 (유료 서비스 항목의 문구. 무료 등급: 확인 불가) [L1] | **예, 거부 방법을 찾지 못함**. 제품과 기계학습 기술 개선에 쓰고 사람이 읽을 수 있음 [L1] | 악용 감시용 55일 [L3]. 개선에 쓴 내용: 확인 불가 | **무료 등급에 민감·기밀·개인정보 제출 금지**. **18세 미만이 쓸 만한 서비스에 사용 금지**. 소비자용 아님. EEA·스위스·영국 이용자에게는 유료만 [L1] |
| Cohere | Cohere Inc., 캐나다 [H1] | 캐나다, 미국, 영국 등 [H2] | **예**. 체험 이용자의 입력·출력을 연구개발과 제품 개선에 씀 [H2]. Settings > Data Controls 토글이 있으나 [H3] 체험 키의 연구개발 이용까지 막는지: 확인 불가 | SaaS 기록 30일 [H3]. 체험 이용자: 확인 불가 | **체험 키는 운영·상업 목적 금지** [H4]. 개인정보 제출 금지 [H2] |
| NVIDIA | NVIDIA Corporation, 미국 [N1] | 확인 불가 | **예, 거부 방법을 찾지 못함**. AI 모델을 포함한 제품 개선에 씀 [N1 3.3항] | 세션 뒤 저장·이용하지 않는 것이 원칙이나 [N1 2.3항] 3.3항의 개선·보안 기록은 예외로 읽힘. 그 기간: 확인 불가 | **운영 이용 금지, 내부 시험·평가만** [N1 1.2·1.4항]. **개인정보·기밀 제출 금지** [N1 2.6·4.3항] |

## 출처

- [G1] https://console.groq.com/docs/legal/services-agreement (2026-06-22 개정)
- [G2] https://console.groq.com/docs/your-data
- [C1] https://www.cerebras.ai/terms-of-service (2024-08-27 시행)
- [C2] https://www.cerebras.ai/privacy-policy (2024-08-27 시행)
- [C3] https://inference-docs.cerebras.ai/support/rate-limits
- [O1] https://openrouter.ai/terms (2026-08-31 개정)
- [O2] https://openrouter.ai/privacy (2026-12-02 개정)
- [O3] https://openrouter.ai/docs/guides/privacy/data-collection
- [O4] https://openrouter.ai/docs/guides/privacy/provider-logging
- [O5] https://openrouter.ai/docs/faq
- [M1] https://legal.mistral.ai/terms/commercial-terms-of-service (2026-09-25 시행)
- [M2] https://help.mistral.ai/en/articles/347629-where-do-you-store-my-data-or-my-organization-s-data
- [M3] https://docs.mistral.ai/inference/regional-inference
- [M4] https://help.mistral.ai/en/articles/347617-do-you-use-my-user-data-to-train-your-artificial-intelligence-models
- [M5] https://help.mistral.ai/en/articles/455207-can-i-opt-out-of-my-input-or-output-data-being-used-for-training
- [M6] https://legal.mistral.ai/terms/privacy-policy/ (2026-09-03 시행)
- [M7] https://docs.mistral.ai/resources/glossary
- [M8] https://docs.mistral.ai/resources/error-glossary
- [L1] https://aistudio.google.com/docs/terms (2026-03-23 시행, 옛 주소 https://ai.google.dev/gemini-api/terms)
- [L2] https://developers.google.com/terms
- [L3] https://aistudio.google.com/docs/usage-policies
- [H1] https://cohere.com/saas-agreement (2026-11-30 개정)
- [H2] https://cohere.com/privacy (2026-05-01 개정)
- [H3] https://cohere.com/enterprise-data-commitments (옛 주소 https://cohere.com/data-usage-policy)
- [H4] https://cohere.com/pricing
- [N1] https://assets.ngc.nvidia.com/products/api-catalog/legal/NVIDIA%20API%20Trial%20Terms%20of%20Service.pdf (PDF 생성일 2025-10-07)
