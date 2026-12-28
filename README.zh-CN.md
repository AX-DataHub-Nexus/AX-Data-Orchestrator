# Nexus

[English](README.md) | [한국어](README.ko.md) | [日本語](README.ja.md) | **简体中文**

Nexus(代号 UDCP)是一个由 AI 辅助的数据平台。你可以接入 HTTP API、数据库、S3 等数据源,通过流水线加工数据,再把结果以数据集的形式发布为 API,每个数据集都带有自己的 OpenAPI 文档。AI 数据助手会协助你寻找数据源、整理数据。一切都在多租户工作区中运行:元数据通过 Postgres 行级安全(RLS)隔离,数据层则按租户划分独立 schema。

> 状态:正在积极开发中。进度记录在 [docs/architecture/roadmap.md](docs/architecture/roadmap.md) 和 [docs/context/progress.md](docs/context/progress.md)。

## 技术栈

| 领域 | 技术 |
|---|---|
| 后端(API) | Python 3.12+、FastAPI、SQLAlchemy 2、Alembic、psycopg 3 |
| 数据库 | PostgreSQL 17,RLS(`FORCE`、`app.tenant_id`),数据库角色分离(migrator、app、system) |
| 缓存/会话 | Valkey 8 |
| Worker | `udcp.worker`(同一代码库):任务分发、租约、reaper、定时刷新、outbox relay |
| 控制台 | React 19、Vite 8、TypeScript 7、Tailwind CSS 4、Three.js 0.188、React Flow(`@xyflow/react`)、Playwright |
| 对象存储 | 兼容 S3:本地使用 SeaweedFS,生产使用 Cloudflare R2 |
| 认证 | 由 API 直接处理的 Google OIDC(BFF),密封会话 Cookie;本地开发登录仅在开发环境可用 |
| AI | Gemini;可选的自托管 freellmapi 路由;工作区 BYOK 密钥(Anthropic、OpenAI、Gemini 等) |
| 密钥管理 | 信封加密(租户 DEK,KEK 来自密钥环或 OpenBao/Vault Transit) |
| 可观测性 | OpenTelemetry、Prometheus、Loki、Tempo、Grafana(本地);通过 OTLP 接入 Grafana Cloud(生产) |
| CI | GitHub Actions、Dependabot |

## 架构

```mermaid
flowchart LR
  U[浏览器] --> C[控制台<br/>React + Vite]
  C -- /api --> A[API<br/>FastAPI]
  A --> G[Google OIDC]
  A --> P[(Postgres 17<br/>RLS + 按租户 schema)]
  A --> V[(Valkey<br/>会话、限流)]
  A --> AI[AI 提供商<br/>Gemini / freellmapi / BYOK]
  W[Worker] --> P
  W --> S[(S3: SeaweedFS / R2)]
  W --> SRC[数据源<br/>HTTP, DB, S3]
  A --> S
  Client[API 客户端] -- 令牌 --> A
```

Worker 把数据源的数据写入 S3 中不可变的 RAW 对象,再生成带版本的数据集。数据集通过工作区 API 令牌和每个数据集的 OpenAPI 文档提供给 API 客户端。详细设计见 [docs/architecture/01-system-architecture.md](docs/architecture/01-system-architecture.md)。

## 目录结构

```text
.
├── apps/
│   ├── api-server/          # FastAPI API 与 worker(包 `udcp`)、测试、Dockerfile
│   └── control-center/      # 控制台(React + Vite),e2e/ 下为 Playwright E2E
├── database/migrations/     # Alembic 迁移
├── packages/
│   ├── shared/errors/       # 公共错误码
│   ├── state-machine/       # 状态机定义(definitions.json)
│   └── types/               # OpenAPI 文档及生成的 TypeScript 类型(make types)
├── infrastructure/
│   ├── docker/              # compose 文件(本地、预发、生产)和 Dockerfile
│   ├── postgres/            # 初始化脚本(数据库角色)、WAL-G
│   ├── monitoring/          # OTel、Prometheus、Tempo、Grafana 配置
│   ├── gcp/                 # GCP VM 引导、密钥服务单元、账单熔断开关(ADR-0015,未启用)
│   ├── caddy/               # 反向代理配置
│   ├── keycloak/            # 旧的 Keycloak realm(不在登录路径上)
│   └── openbao/             # OpenBao 配置(KEK 的 KMS)
├── scripts/                 # 生成 env、校验、备份、AI 评测、测试清理
├── prototypes/              # 仅供参考,不是生产代码
├── docs/                    # 设计文档、ADR、运维、安全(见 docs/README.zh-CN.md)
├── AGENTS.md                # 编码代理与贡献者规则
└── Makefile                 # 全部开发命令(见各命令的 `##` 注释)
```

## 快速开始(本地开发)

前置条件:Docker(含 Compose)、Python 3.12+ 和 [uv](https://docs.astral.sh/uv/)、Node.js 22+(CI 使用 Node 26)。

```sh
make env        # 生成本地 .env 和 S3 凭据(只需一次;切勿提交 .env 或 .local/)
make up         # 核心服务:postgres、valkey、s3(另含 mailpit、keycloak);make up-obs 会再启动可观测性组件
make migrate    # 执行数据库迁移
make verify     # 真实的连通性与权限检查,必须全部 PASS
```

然后在三个终端中分别运行:

```sh
make api        # API:http://127.0.0.1:8000(Swagger UI:/api/v1/docs,生产环境除外)
make worker     # 后台 worker
cd apps/control-center && npm install && npm run dev   # 控制台:http://127.0.0.1:5173(或 make ui)
```

控制台开发服务器会把 `/api` 代理到 8000 端口的 API。

本地端口(`make env` 写入的默认值,仅绑定 127.0.0.1):Postgres 15432、Valkey 16379、S3 18333、Mailpit UI 18025、Grafana 13000、Prometheus 19090。

其他命令:

| 命令 | 作用 |
|---|---|
| `make test` | 针对本地真实 Postgres 的 API 测试,结束后删除测试工作区 |
| `make e2e` | 控制台 E2E(Playwright),需要 `make api`、`make worker`、`npm run dev` 正在运行 |
| `make fixtures` | 用于连接测试的临时源数据库(MySQL、ClickHouse、MongoDB、SQL Server、Elasticsearch、Oracle) |
| `make ci` | CI 的全部检查(ruff、import 边界、migrate、verify、test、控制台构建与 lint) |
| `make types` | 根据 OpenAPI 重新生成 `packages/types/api.ts` |
| `make down` | 停止整套服务 |

> 警告:`docker compose down -v` 会删除数据卷,请勿随意执行。

### 可选:免费 AI 模型路由

你可以自行部署 [freellmapi](https://github.com/tashfeenahmed/freellmapi)(MIT),作为本地 OpenAI 兼容路由,例如 `http://localhost:3001/v1`。在 `.env` 中设置以下变量,API 就会使用它:

- `UDCP_AI_FREE_MODEL`
- `UDCP_AI_FREELLMAPI_URL`
- `FREELLMAPI_API_KEY`

如果这些变量和 `GEMINI_API_KEY` 都未设置,AI 功能会显示为"未配置"。

## 配置

所有配置都是环境变量。[.env.example](.env.example) 列出了全部变量名及说明;`make env` 会生成本地使用的 `.env`。切勿把密钥值写进代码、文档、Issue 或聊天中。

## 部署

生产环境正在迁移到无需绑卡的免费方案:Cloudflare Pages(控制台)、Render(API)、Neon(Postgres)、Cloudflare R2(存储)。决策记录见 [docs/adr/ADR-0016-no-card-hosting.md](docs/adr/ADR-0016-no-card-hosting.md)(编写中)。此前的单台 GCP e2-micro VM 方案([ADR-0015](docs/adr/ADR-0015-free-split-hosting.md)、[docs/operations/deploy.md](docs/operations/deploy.md))予以保留,但目前未启用。生产环境必须始终控制在免费额度内([ADR-0012](docs/adr/ADR-0012-free-tier-operations.md))。任何部署都需要明确批准。

## 安全

- 安全架构:[docs/security/security-architecture.md](docs/security/security-architecture.md)
- 密钥绝不出现在代码、文档、日志或浏览器中。密钥以信封加密方式存储,且只能写入、无法再次查看。
- 发现漏洞时请不要提交公开 Issue。请使用本仓库的 GitHub 私密漏洞报告功能,或私下联系维护者。

## 参与贡献

1. 从 `main` 创建分支并提交 Pull Request。
2. 必须通过 CI(`.github/workflows/ci.yml`)。请先在本地运行 `make ci`。
3. 评审会根据 [CODEOWNERS](.github/CODEOWNERS) 自动分配给 `api`、`console`、`infra` 团队。
4. 遵守 [AGENTS.md](AGENTS.md):状态变更只能经由状态机,错误使用统一错误模型,真实测试通过之前不得标记为完成。

## 许可证

许可证:尚未确定。
