"""Connections may use OAuth 2.0 client credentials (auth_type 'oauth2', custom REST only; udcp/connections.oauth_token)."""
from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.connections drop constraint connections_auth_type_check;
    alter table platform.connections add constraint connections_auth_type_check
      check (auth_type in ('api_key', 'bearer', 'basic', 'oauth2', 'none'));
    """)


def downgrade() -> None:
    op.execute("""
    alter table platform.connections drop constraint connections_auth_type_check;
    alter table platform.connections add constraint connections_auth_type_check check (auth_type in ('api_key', 'bearer', 'basic', 'none'));
    """)
