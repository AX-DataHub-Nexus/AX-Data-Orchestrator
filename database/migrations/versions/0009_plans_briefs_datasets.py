"""Plans, data briefs and datasets (docs/architecture/12).

- tenants.plan: 'free' or 'pro'. The AI assistant (chat) is pro only. Set by udcp_system (billing, stage 8);
  the app role can read it and never change it.
- briefs: a need written down: goal and the fields the user wants. Made from the guided form or by the
  assistant; a dataset can point at the brief it serves, which lets us check coverage later.
- datasets / dataset_versions: a source (connection + path) and each ingest of it. A version points at the
  immutable RAW object and the parsed records in the platform object store, and keeps the schema, the profile
  and the improvement suggestions computed from the data.
Composite FKs (id, tenant_id) keep every child in its parent's tenant, as in 0006.
"""
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"


def rls(table: str) -> str:
    return f"""
    alter table platform.{table} enable row level security;
    alter table platform.{table} force row level security;
    create policy tenant_isolation on platform.{table} using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    """


def upgrade() -> None:
    op.execute(f"""
    alter table platform.tenants add column plan text not null default 'free' check (plan in ('free', 'pro'));
    alter table platform.jobs add constraint jobs_id_tenant unique (id, tenant_id);

    create table platform.briefs (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      title text not null check (length(title) between 1 and 200),
      goal text not null default '' check (length(goal) <= 4000),
      fields jsonb not null default '[]' check (jsonb_typeof(fields) = 'array' and jsonb_array_length(fields) <= 50),
      source text not null default 'form' check (source in ('form', 'assistant')),
      created_by text not null,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      unique (id, tenant_id)
    );
    {rls("briefs")}
    grant select, insert, delete on platform.briefs to udcp_app;
    grant update (title, goal, fields, updated_at) on platform.briefs to udcp_app;
    grant select, insert, update, delete on platform.briefs to udcp_system;

    create table platform.datasets (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      connection_id uuid not null,
      brief_id uuid,
      name text not null check (length(name) between 1 and 100),
      source jsonb not null check (jsonb_typeof(source) = 'object' and length(source::text) <= 2048),
      created_by text not null,
      created_at timestamptz not null default now(),
      unique (tenant_id, name),
      unique (id, tenant_id),
      foreign key (connection_id, tenant_id) references platform.connections (id, tenant_id),
      foreign key (brief_id, tenant_id) references platform.briefs (id, tenant_id)
    );
    create index datasets_connection on platform.datasets (connection_id);
    {rls("datasets")}
    grant select, insert on platform.datasets to udcp_app;
    grant select, insert, update, delete on platform.datasets to udcp_system;

    create table platform.dataset_versions (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      dataset_id uuid not null,
      job_id uuid,
      raw_key text not null,
      data_key text not null,
      row_count int not null check (row_count >= 0),
      fields jsonb not null default '[]',
      profile jsonb not null default '{{}}',
      suggestions jsonb not null default '[]',
      created_at timestamptz not null default now(),
      foreign key (dataset_id, tenant_id) references platform.datasets (id, tenant_id),
      foreign key (job_id, tenant_id) references platform.jobs (id, tenant_id)
    );
    create index dataset_versions_dataset on platform.dataset_versions (dataset_id, created_at desc);
    {rls("dataset_versions")}
    -- append-only: a version is never edited; a refresh adds a new one
    grant select, insert on platform.dataset_versions to udcp_app;
    grant select, insert, update, delete on platform.dataset_versions to udcp_system;
    """)


def downgrade() -> None:
    op.execute("""
    drop table platform.dataset_versions;
    drop table platform.datasets;
    drop table platform.briefs;
    alter table platform.jobs drop constraint jobs_id_tenant;
    alter table platform.tenants drop column plan;
    """)
