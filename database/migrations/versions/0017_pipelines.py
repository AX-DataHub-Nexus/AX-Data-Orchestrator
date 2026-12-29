"""Data pipelines: a saved node graph (sources -> transforms -> output) run on demand (udcp/pipelines.py).

- The graph is JSON validated by the API (node types, at most 50 nodes, no cycles). It holds ids and settings only,
  never data or secrets; connection secrets stay in secret_versions and are unsealed per run.
- RLS keeps every workspace to its own rows. Deleted with the workspace (worker.PURGE_TABLES).
"""
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"


def upgrade() -> None:
    op.execute(f"""
    create table platform.pipelines (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      name text not null check (length(name) between 1 and 80),
      graph jsonb not null default '{{"nodes": [], "edges": []}}',
      created_by text not null,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now()
    );
    create index pipelines_tenant on platform.pipelines (tenant_id, updated_at desc);
    alter table platform.pipelines enable row level security;
    alter table platform.pipelines force row level security;
    create policy tenant_isolation on platform.pipelines using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    grant select, insert, delete on platform.pipelines to udcp_app;
    grant update (name, graph, updated_at) on platform.pipelines to udcp_app;
    grant select, delete on platform.pipelines to udcp_system;
    """)


def downgrade() -> None:
    op.execute("drop table platform.pipelines;")
