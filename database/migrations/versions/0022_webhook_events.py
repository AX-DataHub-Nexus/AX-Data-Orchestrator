"""Inbound webhooks (P2): a webhook connection receives JSON events at /api/v1/hooks/{connection id}.

- The sender signs each body with the connection's secret (HMAC-SHA256, GitHub-style header); the secret stays in the
  Vault. Events are stored once per (connection, body hash), so a replayed body is not stored twice.
- webhook_target is the one doorway before a tenant is known: it returns the tenant of a webhook connection, only
  while the connection is set up (not NOT_CONFIGURED/DISABLED) and its workspace is ACTIVE.
- Retention: the worker deletes events older than 30 days (udcp_system).
"""
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"


def upgrade() -> None:
    op.execute(f"""
    create table platform.webhook_events (
      id bigint generated always as identity primary key,
      tenant_id uuid not null references platform.tenants(id),
      connection_id uuid not null references platform.connections(id) on delete cascade,
      body_sha256 bytea not null check (length(body_sha256) = 32),
      body jsonb not null,
      received_at timestamptz not null default now(),
      unique (connection_id, body_sha256)
    );
    alter table platform.webhook_events enable row level security;
    alter table platform.webhook_events force row level security;
    create policy tenant_isolation on platform.webhook_events using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    create index webhook_events_recent on platform.webhook_events (tenant_id, connection_id, received_at desc);
    create index webhook_events_age on platform.webhook_events (received_at);
    grant select, insert on platform.webhook_events to udcp_app;
    grant select, delete on platform.webhook_events to udcp_system;

    -- owner-only doorway (udcp_owner is NOLOGIN; see 0003)
    create policy owner_webhook_lookup on platform.connections for select to udcp_owner using (true);

    create function platform.webhook_target(p_id uuid)
    returns uuid
    language sql stable security definer set search_path = pg_catalog, platform as $$
      select c.tenant_id from platform.connections c join platform.tenants t on t.id = c.tenant_id
       where c.id = p_id and c.preset = 'webhook' and c.state not in ('NOT_CONFIGURED', 'DISABLED') and t.state = 'ACTIVE'
    $$;
    revoke all on function platform.webhook_target(uuid) from public;
    grant execute on function platform.webhook_target(uuid) to udcp_app;
    """)


def downgrade() -> None:
    op.execute("""drop function platform.webhook_target(uuid);
    drop policy owner_webhook_lookup on platform.connections;
    drop table platform.webhook_events;""")
