"""Per-dataset API tokens: a scope may also be 'datasets/<uuid>', so the token reaches only /api/v1/datasets/<uuid>...

The path-prefix check that already enforces scopes (auth.caller) covers it unchanged. Up to 25 entries (5 areas plus
20 datasets). Downgrade fails while such a token exists (the old check rejects it): revoke and delete those first.
"""
from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

ENTRY = r"(datasets|pipelines|connections|briefs|assistant|datasets/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})"


def upgrade() -> None:
    op.execute(f"""
    alter table platform.api_tokens drop constraint api_tokens_scopes_check;
    alter table platform.api_tokens add constraint api_tokens_scopes_check check (scopes is null or (
      cardinality(scopes) between 1 and 25 and array_to_string(scopes, ',') ~ '^{ENTRY}(,{ENTRY})*$'));
    """)


def downgrade() -> None:
    op.execute("""
    alter table platform.api_tokens drop constraint api_tokens_scopes_check;
    alter table platform.api_tokens add constraint api_tokens_scopes_check check (scopes is null or (
      cardinality(scopes) between 1 and 5 and scopes <@ array['datasets', 'pipelines', 'connections', 'briefs', 'assistant']));
    """)
