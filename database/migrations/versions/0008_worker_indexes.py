"""Index for the worker's secret expiry sweep (database review M5): it scans current keys with an expiry every 30 s."""
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("create index secret_versions_expiry on platform.secret_versions (expires_at) "
               "where status = 'current' and expires_at is not null;")


def downgrade() -> None:
    op.execute("drop index platform.secret_versions_expiry;")
