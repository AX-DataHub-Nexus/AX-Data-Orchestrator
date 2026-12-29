# Nexus ドキュメント

[English](README.md) | [한국어](README.ko.md) | **日本語** | [简体中文](README.zh-CN.md)

docs フォルダの目次です。詳細な設計書は元の言語(主に韓国語)のまま管理しており、翻訳しているのは README だけです。[プロジェクトの README](../README.ja.md) に戻る。

## まず読むもの

- [architecture/roadmap.md](architecture/roadmap.md): フェーズ、範囲、完了状況
- [context/progress.md](context/progress.md): 日付ごとの作業ログ
- [../AGENTS.md](../AGENTS.md): エージェントとコントリビューター向けルール

## architecture/(設計)

| ドキュメント | 内容 |
|---|---|
| [00-gap-analysis-and-critical-review.md](architecture/00-gap-analysis-and-critical-review.md) | 現状、目標とのギャップ、指示書の批判的レビュー |
| [01-system-architecture.md](architecture/01-system-architecture.md) | 全体アーキテクチャ、レイヤーごとの責務、サービス間通信 |
| [04-state-machines.md](architecture/04-state-machines.md) | ステートマシンと遷移表 |
| [05-error-model.md](architecture/05-error-model.md) | エラーコード体系と例外処理 |
| [07-adapter-interface.md](architecture/07-adapter-interface.md) | Connector・エンジンアダプターのインターフェース |
| [10-ai-provider-capability-matrix.md](architecture/10-ai-provider-capability-matrix.md) | AI プロバイダーごとの実際の対応範囲 |
| [11-multi-ai-orchestration.md](architecture/11-multi-ai-orchestration.md) | マルチ AI エージェントのオーケストレーション |
| [12-data-assistant-flow.md](architecture/12-data-assistant-flow.md) | データアシスタントの流れ: ニーズ、調査、接続、データセット、提案 |
| [13-five-modules.md](architecture/13-five-modules.md) | 5つのモジュール: 最初の版の範囲、リスク、無料プランでの実現性(提案) |
| [roadmap.md](architecture/roadmap.md) | フェーズ別ロードマップ |
| [test-plan.md](architecture/test-plan.md) | テスト計画と完了基準 |

## adr/(アーキテクチャ決定記録)

| ADR | 決定 |
|---|---|
| [ADR-0002](adr/ADR-0002-backend-runtime.md) | バックエンドランタイム: Python FastAPI |
| [ADR-0003](adr/ADR-0003-modular-monolith.md) | モジュラーモノリス |
| [ADR-0004](adr/ADR-0004-object-storage.md) | オブジェクトストレージ |
| [ADR-0005](adr/ADR-0005-external-engines-scope.md) | 外部エンジンの範囲 |
| [ADR-0006](adr/ADR-0006-state-and-events.md) | 状態の SoT とイベント |
| [ADR-0007](adr/ADR-0007-multi-tenancy.md) | マルチテナンシー: メタデータは RLS、データはテナント別スキーマ |
| [ADR-0008](adr/ADR-0008-product-scope.md) | プロダクトの範囲 |
| [ADR-0009](adr/ADR-0009-drop-airbyte.md) | Airbyte の不採用 |
| [ADR-0010](adr/ADR-0010-auth-mfa-sessions.md) | ログイン、二要素認証、セッションポリシー |
| [ADR-0011](adr/ADR-0011-internal-db-and-source-coverage.md) | 内部 DB の選定とデータソースの範囲 |
| [ADR-0012](adr/ADR-0012-free-tier-operations.md) | 無料枠での運用: ネットワーク、デプロイ、バックアップ、通知、KMS |
| [ADR-0013](adr/ADR-0013-internal-model-growth.md) | 内部モデルの成長ループ(撤回、記録用) |
| [ADR-0014](adr/ADR-0014-credit-billing.md) | サブスクリプションではなくクレジットチャージ |
| [ADR-0015](adr/ADR-0015-free-split-hosting.md) | GCP e2-micro による無料分散ホスティング(ADR-0016 で置き換え、ファイル削除済み) |
| [ADR-0016](adr/ADR-0016-no-card-hosting.md) | カード不要のホスティング: Cloudflare Pages、Render、Neon、R2(作成中) |
| [ADR-0019](adr/ADR-0019-ontology-manager.md) | オントロジー管理(採択) |

## database/

- [erd.md](database/erd.md): ERD 草案

## operations/

| ドキュメント | 内容 |
|---|---|
| [deploy.md](operations/deploy.md) | Cloudflare Pages + Render + Neon + R2 での本番デプロイ(ADR-0016) |
| [infrastructure.md](operations/infrastructure.md) | Docker Compose のインフラ構成 |
| [retry-recovery.md](operations/retry-recovery.md) | リトライと障害復旧のポリシー |
| [live-verification.md](operations/live-verification.md) | 実アカウント・キーがないと確認できない項目 |

## security/

- [security-architecture.md](security/security-architecture.md): セキュリティと権限のアーキテクチャ

## reviews/

| ドキュメント | 内容 |
|---|---|
| [2026-12-16-critical-review.md](reviews/2026-12-16-critical-review.md) | 批判的レビュー |
| [2026-12-27-role-review.md](reviews/2026-12-27-role-review.md) | ロール別レビューと合意した決定 |
| [2026-12-28-adr-0015-security-review.md](reviews/2026-12-28-adr-0015-security-review.md) | ADR-0015 のセキュリティレビュー |

## プロダクトとデザイン(リポジトリ直下)

- [../PRODUCT.md](../PRODUCT.md): プロダクト定義
- [../DESIGN.md](../DESIGN.md): ビジュアルデザインシステム
