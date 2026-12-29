"""Receipt link per payment: the card receipt (매출전표) page the payment company issues for each charge."""
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.payments add column receipt_url text
      check (receipt_url is null or (receipt_url like 'https://%' and length(receipt_url) <= 500));
    """)


def downgrade() -> None:
    op.execute("alter table platform.payments drop column receipt_url;")
