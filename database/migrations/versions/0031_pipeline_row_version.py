"""Pipeline optimistic locking (launch audit: concurrent edits).

PUT /pipelines/{id} carries the row_version it loaded; the update only applies when it still matches, else
CONFLICT.CONCURRENT_UPDATE, so one editor's save never silently overwrites another's.
"""
from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.pipelines add column row_version integer not null default 0;
    grant update (row_version) on platform.pipelines to udcp_app;
    """)


def downgrade() -> None:
    op.execute("alter table platform.pipelines drop column row_version")
