# Nexus 文档

[English](README.md) | [한국어](README.ko.md) | [日本語](README.ja.md) | **简体中文**

本页是 docs 目录的索引。详细设计文档保留其原始语言(大多为韩语),只有 README 提供翻译。[返回项目 README](../README.zh-CN.md)。

## 从这里开始

- [architecture/roadmap.md](architecture/roadmap.md):阶段、范围与完成情况
- [context/progress.md](context/progress.md):按日期记录的工作日志
- [../AGENTS.md](../AGENTS.md):代理与贡献者规则

## architecture/(设计)

| 文档 | 内容 |
|---|---|
| [00-gap-analysis-and-critical-review.md](architecture/00-gap-analysis-and-critical-review.md) | 现状、与目标的差距、对需求说明的批判性审视 |
| [01-system-architecture.md](architecture/01-system-architecture.md) | 整体架构、各层职责、服务间通信 |
| [04-state-machines.md](architecture/04-state-machines.md) | 状态机与状态转移表 |
| [05-error-model.md](architecture/05-error-model.md) | 错误码体系与异常处理 |
| [07-adapter-interface.md](architecture/07-adapter-interface.md) | Connector 与引擎适配器接口 |
| [10-ai-provider-capability-matrix.md](architecture/10-ai-provider-capability-matrix.md) | 各 AI 提供商的实际支持范围 |
| [11-multi-ai-orchestration.md](architecture/11-multi-ai-orchestration.md) | 多 AI 代理编排 |
| [12-data-assistant-flow.md](architecture/12-data-assistant-flow.md) | 数据助手流程:需求、调研、连接、数据集、建议 |
| [13-five-modules.md](architecture/13-five-modules.md) | 五个模块:首个可用版本、风险、免费套餐可行性(提案) |
| [roadmap.md](architecture/roadmap.md) | 分阶段路线图 |
| [test-plan.md](architecture/test-plan.md) | 测试计划与完成标准 |

## adr/(架构决策记录)

| ADR | 决策 |
|---|---|
| [ADR-0002](adr/ADR-0002-backend-runtime.md) | 后端运行时:Python FastAPI |
| [ADR-0003](adr/ADR-0003-modular-monolith.md) | 模块化单体 |
| [ADR-0004](adr/ADR-0004-object-storage.md) | 对象存储 |
| [ADR-0005](adr/ADR-0005-external-engines-scope.md) | 外部引擎范围 |
| [ADR-0006](adr/ADR-0006-state-and-events.md) | 状态的唯一事实来源与事件 |
| [ADR-0007](adr/ADR-0007-multi-tenancy.md) | 多租户:元数据用 RLS,数据按租户 schema |
| [ADR-0008](adr/ADR-0008-product-scope.md) | 产品范围 |
| [ADR-0009](adr/ADR-0009-drop-airbyte.md) | 不采用 Airbyte |
| [ADR-0010](adr/ADR-0010-auth-mfa-sessions.md) | 登录、双因素认证与会话策略 |
| [ADR-0011](adr/ADR-0011-internal-db-and-source-coverage.md) | 内部数据库选型与数据源覆盖范围 |
| [ADR-0012](adr/ADR-0012-free-tier-operations.md) | 免费额度下的运维:网络、部署、备份、告警、KMS |
| [ADR-0013](adr/ADR-0013-internal-model-growth.md) | 内部模型成长循环(已撤回,仅作记录) |
| [ADR-0014](adr/ADR-0014-credit-billing.md) | 以积分充值代替订阅 |
| [ADR-0015](adr/ADR-0015-free-split-hosting.md) | 基于 GCP e2-micro 的免费分布式托管(已由 ADR-0016 取代,文件已删除) |
| [ADR-0016](adr/ADR-0016-no-card-hosting.md) | 无需绑卡的托管:Cloudflare Pages、Render、Neon、R2(编写中) |
| [ADR-0019](adr/ADR-0019-ontology-manager.md) | 本体管理器(已采纳) |

## database/

- [erd.md](database/erd.md):ERD 草稿

## operations/

| 文档 | 内容 |
|---|---|
| [deploy.md](operations/deploy.md) | 在 Cloudflare Pages + Render + Neon + R2 上的生产部署(ADR-0016) |
| [infrastructure.md](operations/infrastructure.md) | Docker Compose 基础设施布局 |
| [retry-recovery.md](operations/retry-recovery.md) | 重试与故障恢复策略 |
| [live-verification.md](operations/live-verification.md) | 需要真实账号或密钥才能验证的项目 |

## security/

- [security-architecture.md](security/security-architecture.md):安全与权限架构

## reviews/

| 文档 | 内容 |
|---|---|
| [2026-12-16-critical-review.md](reviews/2026-12-16-critical-review.md) | 批判性审查 |
| [2026-12-27-role-review.md](reviews/2026-12-27-role-review.md) | 分角色评审及达成的决定 |
| [2026-12-28-adr-0015-security-review.md](reviews/2026-12-28-adr-0015-security-review.md) | ADR-0015 安全评审 |

## 产品与设计(仓库根目录)

- [../PRODUCT.md](../PRODUCT.md):产品定义
- [../DESIGN.md](../DESIGN.md):视觉设计系统
