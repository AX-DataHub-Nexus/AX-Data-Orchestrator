"""Dataset lifecycle and lookup costs (review 2026-12-27, docs/reviews/2026-12-27-role-review.md).

- jobs.dataset_id: a stored copy of payload->>'dataset_id'. The latest-ingest lookup (dataset list, schedule) filters on
  it; an expression index on payload->>... is not reliably usable under FORCE RLS, a plain text column is.
- dataset_versions.content_sha256: the data JSONL's hash, so an unchanged refresh makes no new version.
- udcp_app may delete a dataset and its versions (DELETE /datasets/{id}); the worker prunes old versions (udcp_system).
- audit_events(occurred_at): the retention sweep's filter.
- webhook_events FK carries the tenant, like every other tenant child table (0006).
"""
from alembic import op

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.jobs add column dataset_id text generated always as (payload->>'dataset_id') stored;
    create index jobs_dataset_latest on platform.jobs (dataset_id, created_at desc) where kind = 'dataset.ingest';

    alter table platform.dataset_versions add column content_sha256 bytea check (length(content_sha256) = 32);
    grant delete on platform.datasets, platform.dataset_versions to udcp_app;

    create index audit_events_age on audit.audit_events (occurred_at);

    -- validating the new FK reads both tables as their owner; FORCE RLS would demand a tenant context there
    alter table platform.webhook_events no force row level security;
    alter table platform.connections no force row level security;
    alter table platform.webhook_events drop constraint webhook_events_connection_id_fkey;
    alter table platform.webhook_events add constraint webhook_events_connection_tenant
      foreign key (connection_id, tenant_id) references platform.connections (id, tenant_id) on delete cascade;
    alter table platform.webhook_events force row level security;
    alter table platform.connections force row level security;
    """)


def downgrade() -> None:
    op.execute("""
    alter table platform.webhook_events drop constraint webhook_events_connection_tenant;
    alter table platform.webhook_events add foreign key (connection_id) references platform.connections(id) on delete cascade;
    drop index audit.audit_events_age;
    revoke delete on platform.datasets, platform.dataset_versions from udcp_app;
    alter table platform.dataset_versions drop column content_sha256;
    drop index platform.jobs_dataset_latest;
    alter table platform.jobs drop column dataset_id;
    """)
