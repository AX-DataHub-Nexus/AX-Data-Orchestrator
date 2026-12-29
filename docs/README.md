# Nexus documentation

**English** | [한국어](README.ko.md) | [日本語](README.ja.md) | [简体中文](README.zh-CN.md)

This page indexes the docs folder. The detailed design documents stay in their original language, which is mostly Korean; only the READMEs are translated. Back to the [project README](../README.md).

## Start here

- [architecture/roadmap.md](architecture/roadmap.md): phases, scope and what is done
- [context/progress.md](context/progress.md): dated work log
- [../AGENTS.md](../AGENTS.md): rules for agents and contributors

## architecture/ (design)

| Document | About |
|---|---|
| [00-gap-analysis-and-critical-review.md](architecture/00-gap-analysis-and-critical-review.md) | Current state, gaps against the goal, critical review of the brief |
| [01-system-architecture.md](architecture/01-system-architecture.md) | Overall architecture, layer responsibilities, service communication |
| [04-state-machines.md](architecture/04-state-machines.md) | State machines and transition tables |
| [05-error-model.md](architecture/05-error-model.md) | Error codes and exception handling |
| [07-adapter-interface.md](architecture/07-adapter-interface.md) | Connector and engine adapter interfaces |
| [10-ai-provider-capability-matrix.md](architecture/10-ai-provider-capability-matrix.md) | What each AI provider actually supports |
| [11-multi-ai-orchestration.md](architecture/11-multi-ai-orchestration.md) | Multi-AI agent orchestration |
| [12-data-assistant-flow.md](architecture/12-data-assistant-flow.md) | Data assistant flow: need, research, connect, dataset, suggestions |
| [13-five-modules.md](architecture/13-five-modules.md) | Five product modules: first usable version, risks, free-tier feasibility (proposed) |
| [roadmap.md](architecture/roadmap.md) | Roadmap by phase |
| [test-plan.md](architecture/test-plan.md) | Test plan and completion criteria |

## adr/ (architecture decision records)

| ADR | Decision |
|---|---|
| [ADR-0002](adr/ADR-0002-backend-runtime.md) | Backend runtime: Python FastAPI |
| [ADR-0003](adr/ADR-0003-modular-monolith.md) | Modular monolith |
| [ADR-0004](adr/ADR-0004-object-storage.md) | Object storage |
| [ADR-0005](adr/ADR-0005-external-engines-scope.md) | Scope of external engines |
| [ADR-0006](adr/ADR-0006-state-and-events.md) | State source of truth and events |
| [ADR-0007](adr/ADR-0007-multi-tenancy.md) | Multi-tenancy: RLS for metadata, schema per tenant for data |
| [ADR-0008](adr/ADR-0008-product-scope.md) | Product scope |
| [ADR-0009](adr/ADR-0009-drop-airbyte.md) | Drop Airbyte |
| [ADR-0010](adr/ADR-0010-auth-mfa-sessions.md) | Login, MFA and session policy |
| [ADR-0011](adr/ADR-0011-internal-db-and-source-coverage.md) | Internal DB choice and source coverage |
| [ADR-0012](adr/ADR-0012-free-tier-operations.md) | Free-tier operations: network, deploy, backup, alerts, KMS |
| [ADR-0013](adr/ADR-0013-internal-model-growth.md) | Internal model growth (withdrawn, kept for the record) |
| [ADR-0014](adr/ADR-0014-credit-billing.md) | Credit top-ups instead of subscriptions |
| [ADR-0015](adr/ADR-0015-free-split-hosting.md) | Free split hosting on GCP e2-micro (superseded by ADR-0016; files deleted) |
| [ADR-0016](adr/ADR-0016-no-card-hosting.md) | No-card hosting: Cloudflare Pages, Render, Neon, R2 (in progress) |
| [ADR-0019](adr/ADR-0019-ontology-manager.md) | Ontology manager (proposed) |

## database/

- [erd.md](database/erd.md): ERD draft

## operations/

| Document | About |
|---|---|
| [deploy.md](operations/deploy.md) | Production deployment on Cloudflare Pages + Render + Neon + R2 (ADR-0016) |
| [infrastructure.md](operations/infrastructure.md) | Docker Compose infrastructure layout |
| [retry-recovery.md](operations/retry-recovery.md) | Retry and failure recovery policy |
| [live-verification.md](operations/live-verification.md) | Checks that need real accounts or keys |

## security/

- [security-architecture.md](security/security-architecture.md): security and access control architecture

## reviews/

| Document | About |
|---|---|
| [2026-12-16-critical-review.md](reviews/2026-12-16-critical-review.md) | Critical review |
| [2026-12-27-role-review.md](reviews/2026-12-27-role-review.md) | Role-by-role review and agreed decisions |
| [2026-12-28-adr-0015-security-review.md](reviews/2026-12-28-adr-0015-security-review.md) | Security review of ADR-0015 |

## Product and design (repository root)

- [../PRODUCT.md](../PRODUCT.md): product definition
- [../DESIGN.md](../DESIGN.md): visual design system
