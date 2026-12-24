"""Secret expiry (docs/security §3, state machine 04: NOT_CONFIGURED [secret.expired]).

expires_at is optional and fixed at insert: the provider's key expiry date the user entered. udcp_app keeps
UPDATE on status only (0006), so an expiry date can only change by storing a new version.
"""
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.secret_versions add column expires_at timestamptz
      check (expires_at is null or expires_at > created_at);
    """)


def downgrade() -> None:
    op.execute("alter table platform.secret_versions drop column expires_at;")
