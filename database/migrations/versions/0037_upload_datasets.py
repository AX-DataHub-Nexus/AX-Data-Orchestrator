"""A dataset may take its rows from an uploaded file (agent connect flow: AI Hub/서울 downloads, any CSV/XLSX/JSON).

source {"upload": {...}} and no connection: the worker parses the staged object raw/<tenant>/<dataset>/upload (udcp/filerows.py)
and stores a version like any other read, so the report, pipelines, exports and the API apply.
"""
from alembic import op

revision = "0037"
down_revision = "0036"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.datasets drop constraint datasets_has_source;
    alter table platform.datasets add constraint datasets_has_source
      check ((connection_id is not null) <> (source ? 'pipeline_id' or source ? 'upload'));
    """)


def downgrade() -> None:
    op.execute("""
    delete from platform.datasets where source ? 'upload';
    alter table platform.datasets drop constraint datasets_has_source;
    alter table platform.datasets add constraint datasets_has_source
      check ((connection_id is not null) <> (source ? 'pipeline_id'));
    """)
