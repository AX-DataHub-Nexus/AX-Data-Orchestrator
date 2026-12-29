"""Narrow the API role's grants on platform.subscriptions (security review of 0011).

The worker turns subscriptions.state into tenants.plan, so the API role must not be able to create a row that is
already ACTIVE or rewrite the plan: INSERT is limited to the columns checkout sets (state takes its PENDING default),
and plan loses its UPDATE grant. State changes still go through the guarded transition function.
"""
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    revoke insert on platform.subscriptions from udcp_app;
    grant insert (tenant_id, plan, provider, created_by) on platform.subscriptions to udcp_app;
    revoke update (plan) on platform.subscriptions from udcp_app;
    """)


def downgrade() -> None:
    op.execute("""
    grant insert on platform.subscriptions to udcp_app;
    grant update (plan) on platform.subscriptions to udcp_app;
    """)
