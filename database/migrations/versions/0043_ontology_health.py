"""Ontology: what is wrong with the data behind each published object type, and finished versions the app may clear.

- ontology_bindings.issues: why the newest data was refused (which property, how many rows). quality: rule breaks, wrong
  types and broken links in the data that is served. Counts and Korean text only, never cell values. null = made before this.
- udcp_app may delete ontology versions and proposal items, but only finished ones: the restrictive policies hold it to
  DISCARDED and RETIRED versions, their items, and SUPERSEDED items. Before, they stayed until the daily sweep and one
  workspace could hold about 46 MB of the 0.5 GB all workspaces share (ADR-0019 §17).
Expand only: the code before this keeps working.
"""
from alembic import op

revision = "0043"
down_revision = "0042"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    create policy finished_only on platform.ontology_versions as restrictive for delete to udcp_app
      using (state in ('DISCARDED', 'RETIRED'));
    create policy finished_only on platform.ontology_proposal_items as restrictive for delete to udcp_app
      using (state = 'SUPERSEDED' or exists (select 1 from platform.ontology_versions v
             where v.id = ontology_version_id and v.state in ('DISCARDED', 'RETIRED')));
    grant delete on platform.ontology_versions, platform.ontology_proposal_items to udcp_app;

    -- last: requests lock versions before bindings, so the same order here cannot deadlock with them
    alter table platform.ontology_bindings add column issues jsonb, add column quality jsonb;
    grant update (issues, quality) on platform.ontology_bindings to udcp_app;
    """)


def downgrade() -> None:
    op.execute("""
    revoke delete on platform.ontology_versions, platform.ontology_proposal_items from udcp_app;
    drop policy finished_only on platform.ontology_proposal_items;
    drop policy finished_only on platform.ontology_versions;
    alter table platform.ontology_bindings drop column issues, drop column quality;
    """)
