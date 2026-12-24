"""Scheduled dataset refresh: every 1, 6 or 24 hours. The worker (udcp_system) queues dataset.ingest when next_sync_at
is due and advances it; the API may only change these two columns (tenant_isolation already covers update)."""
from alembic import op

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.datasets
      add column sync_every_hours int check (sync_every_hours in (1, 6, 24)),
      add column next_sync_at timestamptz,
      add constraint datasets_sync_pair check ((sync_every_hours is null) = (next_sync_at is null));
    create index datasets_sync_due on platform.datasets (next_sync_at) where next_sync_at is not null;
    grant update (sync_every_hours, next_sync_at) on platform.datasets to udcp_app;
    """)


def downgrade() -> None:
    op.execute("""
    revoke update (sync_every_hours, next_sync_at) on platform.datasets from udcp_app;
    drop index platform.datasets_sync_due;
    alter table platform.datasets drop constraint datasets_sync_pair,
      drop column next_sync_at, drop column sync_every_hours;
    """)
