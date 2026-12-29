"""A dataset may take its rows from a saved pipeline (review F1: scheduled runs and stored output).

source {"pipeline_id"} and no connection: the worker runs the pipeline (pipelines.run_graph, no AI call) as the
dataset's creator and stores the result like any other version, so refresh, schedules, exports and the API apply.
"""
from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.datasets alter column connection_id drop not null;
    alter table platform.datasets add constraint datasets_has_source
      check ((connection_id is not null) <> (source ? 'pipeline_id'));
    """)


def downgrade() -> None:
    op.execute("""
    delete from platform.datasets where connection_id is null;
    alter table platform.datasets drop constraint datasets_has_source;
    alter table platform.datasets alter column connection_id set not null;
    """)
