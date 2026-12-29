"""Stored size of each dataset version (RAW + JSONL), for the per-workspace storage quota (audit P0-3).

Versions landed before this migration count as 0 bytes until they are pruned or replaced by a refresh.
"""
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("alter table platform.dataset_versions add column bytes bigint not null default 0 check (bytes >= 0)")


def downgrade() -> None:
    op.execute("alter table platform.dataset_versions drop column bytes")
