# Nexus

[English](README.md) | [한국어](README.ko.md) | **日本語** | [简体中文](README.zh-CN.md)

Nexus(コードネーム UDCP)は、AI がアシストするデータプラットフォームです。HTTP API・データベース・S3 などのデータソースを接続し、パイプラインで加工して、その結果をデータセットごとの OpenAPI ドキュメント付き API として公開します。AI データアシスタントが、ソース探しやデータの整形を手伝います。すべてはマルチテナントのワークスペース内で動き、メタデータは Postgres の行レベルセキュリティ(RLS)で、データ層はテナントごとのスキーマで分離されます。

> ステータス: 開発中です。進捗は [docs/architecture/roadmap.md](docs/architecture/roadmap.md) と [docs/context/progress.md](docs/context/progress.md) で管理しています。

## 技術スタック

| 領域 | 技術 |
|---|---|
| バックエンド(API) | Python 3.12+、FastAPI、SQLAlchemy 2、Alembic、psycopg 3 |
| データベース | PostgreSQL 17、RLS(`FORCE`、`app.tenant_id`)、DB ロール分離(migrator、app、system) |
| キャッシュ・セッション | Valkey 8 |
| ワーカー | `udcp.worker`(同じコードベース): ジョブ配信、リース、reaper、定期更新、outbox relay |
| コンソール | React 19、Vite 8、TypeScript 7、Tailwind CSS 4、Three.js 0.188、React Flow(`@xyflow/react`)、Playwright |
| オブジェクトストレージ | S3 互換: ローカルは SeaweedFS、本番は Cloudflare R2 |
| 認証 | API 自身が処理する Google OIDC(BFF)、封印されたセッション Cookie。ローカル用のログインは開発環境でのみ有効 |
| AI | Gemini、任意のセルフホスト freellmapi ルーター、ワークスペースの BYOK キー(Anthropic、OpenAI、Gemini など) |
| シークレット | エンベロープ暗号化(テナント DEK、KEK はキーリングまたは OpenBao/Vault Transit) |
| 可観測性 | OpenTelemetry、Prometheus、Loki、Tempo、Grafana(ローカル)、OTLP 経由で Grafana Cloud(本番) |
| CI | GitHub Actions、Dependabot |

## アーキテクチャ

```mermaid
flowchart LR
  U[ブラウザ] --> C[コンソール<br/>React + Vite]
  C -- /api --> A[API<br/>FastAPI]
  A --> G[Google OIDC]
  A --> P[(Postgres 17<br/>RLS + テナント別スキーマ)]
  A --> V[(Valkey<br/>セッション、レート制限)]
  A --> AI[AI プロバイダー<br/>Gemini / freellmapi / BYOK]
  W[ワーカー] --> P
  W --> S[(S3: SeaweedFS / R2)]
  W --> SRC[データソース<br/>HTTP, DB, S3]
  A --> S
  Client[API クライアント] -- トークン --> A
```

ワーカーはソースのデータを S3 上の不変な RAW オブジェクトとして取り込み、バージョン付きのデータセットにします。データセットは、ワークスペースの API トークンとデータセットごとの OpenAPI ドキュメントで API クライアントに提供されます。詳しい設計は [docs/architecture/01-system-architecture.md](docs/architecture/01-system-architecture.md) を参照してください。

## ディレクトリ構成

```text
.
├── apps/
│   ├── api-server/          # FastAPI の API とワーカー(パッケージ `udcp`)、テスト、Dockerfile
│   └── control-center/      # コンソール(React + Vite)、e2e/ に Playwright E2E
├── database/migrations/     # Alembic マイグレーション
├── packages/
│   ├── shared/errors/       # 共通エラーコード
│   ├── state-machine/       # ステートマシン定義(definitions.json)
│   └── types/               # OpenAPI ドキュメントと生成された TypeScript 型(make types)
├── infrastructure/
│   ├── docker/              # compose ファイル(ローカル、ステージング、本番)と Dockerfile
│   ├── postgres/            # 初期化スクリプト(DB ロール)、WAL-G
│   ├── monitoring/          # OTel、Prometheus、Tempo、Grafana の設定
│   ├── gcp/                 # GCP VM ブートストラップ、シークレット用ユニット、課金キルスイッチ(ADR-0015、無効)
│   ├── caddy/               # リバースプロキシ設定
│   ├── keycloak/            # 旧 Keycloak realm(ログイン経路では未使用)
│   └── openbao/             # OpenBao 設定(KEK 用 KMS)
├── scripts/                 # env 生成、検証、バックアップ、AI 評価、テスト後片付け
├── prototypes/              # 参考用。本番コードではない
├── docs/                    # 設計書、ADR、運用、セキュリティ(docs/README.ja.md を参照)
├── AGENTS.md                # コーディングエージェントとコントリビューター向けルール
└── Makefile                 # 開発コマンド一式(各コマンドの `##` コメントを参照)
```

## クイックスタート(ローカル開発)

前提: Docker(Compose 付き)、Python 3.12+ と [uv](https://docs.astral.sh/uv/)、Node.js 22+(CI は Node 26)。

```sh
make env        # ローカルの .env と S3 認証情報を生成(初回のみ。.env と .local/ はコミットしない)
make up         # コアサービス: postgres、valkey、s3(mailpit、keycloak も含む)。可観測性も起動するなら make up-obs
make migrate    # DB マイグレーションを適用
make verify     # 実際の接続・権限チェック。すべて PASS であること
```

続いて、3 つのターミナルでそれぞれ実行します。

```sh
make api        # API: http://127.0.0.1:8000(Swagger UI: /api/v1/docs、本番以外)
make worker     # バックグラウンドワーカー
cd apps/control-center && npm install && npm run dev   # コンソール: http://127.0.0.1:5173(または make ui)
```

コンソールの開発サーバーは `/api` をポート 8000 の API にプロキシします。

ローカルのポート(`make env` が書き込むデフォルト値、127.0.0.1 のみにバインド): Postgres 15432、Valkey 16379、S3 18333、Mailpit UI 18025、Grafana 13000、Prometheus 19090。

その他のコマンド:

| コマンド | 内容 |
|---|---|
| `make test` | ローカルの実 Postgres に対する API テスト。終了後にテスト用ワークスペースを削除 |
| `make e2e` | コンソール E2E(Playwright)。`make api`、`make worker`、`npm run dev` の起動が必要 |
| `make fixtures` | 接続テスト用の使い捨てソース DB(MySQL、ClickHouse、MongoDB、SQL Server、Elasticsearch、Oracle) |
| `make ci` | CI のチェック一式(ruff、import 境界、migrate、verify、test、コンソールのビルドと lint) |
| `make types` | OpenAPI から `packages/types/api.ts` を再生成 |
| `make down` | スタックを停止 |

> 注意: `docker compose down -v` はデータボリュームを削除します。安易に実行しないでください。

### 任意: 無料 AI モデルルーター

[freellmapi](https://github.com/tashfeenahmed/freellmapi)(MIT)を、OpenAI 互換のローカルルーターとして自分で立ち上げられます(例: `http://localhost:3001/v1`)。`.env` に次の変数を設定すると、API がこのルーターを使います。

- `UDCP_AI_FREE_MODEL`
- `UDCP_AI_FREELLMAPI_URL`
- `FREELLMAPI_API_KEY`

これらも `GEMINI_API_KEY` もない場合、AI 機能は「未設定」と表示されます。

## 設定

設定はすべて環境変数です。[.env.example](.env.example) に変数名と説明がまとまっており、`make env` がローカル用の `.env` を作成します。シークレットの値は、コード・ドキュメント・Issue・チャットのどこにも書かないでください。

## デプロイ

本番環境は、カード登録不要の無料構成へ移行中です: Cloudflare Pages(コンソール)、Render(API)、Neon(Postgres)、Cloudflare R2(ストレージ)。決定記録は [docs/adr/ADR-0016-no-card-hosting.md](docs/adr/ADR-0016-no-card-hosting.md)(作成中)です。以前の GCP e2-micro VM 1 台構成([ADR-0015](docs/adr/ADR-0015-free-split-hosting.md)、[docs/operations/deploy.md](docs/operations/deploy.md))は残してありますが、現在は使っていません。本番は無料プランの範囲内で運用する必要があります([ADR-0012](docs/adr/ADR-0012-free-tier-operations.md))。デプロイには明示的な承認が必要です。

## セキュリティ

- セキュリティアーキテクチャ: [docs/security/security-architecture.md](docs/security/security-architecture.md)
- シークレットはコード・ドキュメント・ログ・ブラウザに置きません。エンベロープ暗号化で保存し、キーは書き込み専用で再表示できません。
- 脆弱性は公開 Issue で報告しないでください。このリポジトリの GitHub 非公開脆弱性報告機能を使うか、メンテナーに非公開で連絡してください。

## コントリビュート

1. `main` からブランチを作成し、プルリクエストを開きます。
2. CI(`.github/workflows/ci.yml`)が通る必要があります。先にローカルで `make ci` を実行してください。
3. レビュアーは [CODEOWNERS](.github/CODEOWNERS) に従い、`api`、`console`、`infra` チームに自動で依頼されます。
4. [AGENTS.md](AGENTS.md) に従ってください: 状態変更はステートマシン経由のみ、エラーは共通エラーモデルを使い、実際のテストが通るまで完了扱いにしません。

## ライセンス

ライセンス: 未定です。
