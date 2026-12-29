"""Retention of operational tables (launch review 2026-12-27, progress 46).

The worker deletes in batches as udcp_system (worker.prune_tables): published outbox rows after 7 days, idempotency keys
a day after they expire, terminal jobs after 90 days (never one a dataset version or retry points at, nor a dataset's
latest ingest), state history after 730 days (same as audit events, KEEP_AUDIT). Billing records are never pruned.
"""
from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    grant delete on platform.state_transitions to udcp_system;
    create index dataset_versions_job on platform.dataset_versions (job_id) where job_id is not null;
    create index jobs_prune on platform.jobs (updated_at) where state in ('COMPLETED', 'FAILED', 'CANCELLED');
    create index outbox_published on platform.outbox (published_at) where published_at is not null;
    create index state_transitions_age on platform.state_transitions (created_at);
    create index conversations_age on platform.conversations (updated_at);
    """)


def downgrade() -> None:
    op.execute("""
    drop index platform.conversations_age;
    drop index platform.state_transitions_age;
    drop index platform.outbox_published;
    drop index platform.jobs_prune;
    drop index platform.dataset_versions_job;
    revoke delete on platform.state_transitions from udcp_system;
    """)
