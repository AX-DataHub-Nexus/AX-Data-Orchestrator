"""Connection catalog (docs/architecture/12 §browse): the last list of tables, collections, objects or endpoints read
from a connection, so the data browser opens without a live call. Editors refresh it; any member reads it.
It is names and counts only, collected from the source: untrusted data, never instructions (rule 6).
"""
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.connections
      add column catalog jsonb check (catalog is null or (jsonb_typeof(catalog) = 'object' and pg_column_size(catalog) <= 2097152)),
      add column catalog_at timestamptz;
    grant update (catalog, catalog_at) on platform.connections to udcp_app;
    """)


def downgrade() -> None:
    op.execute("""
    revoke update (catalog, catalog_at) on platform.connections from udcp_app;
    alter table platform.connections drop column catalog, drop column catalog_at;
    """)
