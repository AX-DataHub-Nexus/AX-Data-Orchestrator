"""Workspace AI keys (bring your own key, docs/architecture/10 §4).

- One row per workspace and provider. The key is envelope-encrypted with the vault (same columns as secret_versions);
  AAD binds it to tenant, provider, environment and key_id (a fresh random id per save, so a row deleted and
  added again never reuses an AAD). Only a masked hint is ever read back.
- Owners and admins manage it through the API (role checked there); RLS keeps every workspace to its own rows.
- Deleted with the workspace (worker.PURGE_TABLES).
"""
from alembic import op

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"


def upgrade() -> None:
    op.execute(f"""
    create table platform.ai_keys (
      tenant_id uuid not null references platform.tenants(id),
      provider text not null check (provider in ('anthropic', 'openai', 'gemini', 'xai', 'perplexity')),
      key_id uuid not null default gen_random_uuid(),
      kek_id text not null,
      wrapped_dek bytea not null,
      ciphertext bytea not null,
      hint text check (hint is null or length(hint) <= 20),
      created_by text not null,
      updated_at timestamptz not null default now(),
      primary key (tenant_id, provider)
    );
    alter table platform.ai_keys enable row level security;
    alter table platform.ai_keys force row level security;
    create policy tenant_isolation on platform.ai_keys using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    grant select, insert, delete on platform.ai_keys to udcp_app;
    grant update (key_id, kek_id, wrapped_dek, ciphertext, hint, created_by, updated_at) on platform.ai_keys to udcp_app;
    grant select, delete on platform.ai_keys to udcp_system;
    """)


def downgrade() -> None:
    op.execute("drop table platform.ai_keys;")
