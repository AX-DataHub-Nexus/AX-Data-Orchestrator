"""Ontology manager, first version (ADR-0019): definitions, extraction proposals, bindings, and the truncation mark.

- dataset_versions.truncated: the source had (or may have had) more rows than were kept. null = not known (versions made
  before this column). The app may correct this one column: an unchanged refresh makes no new version, yet the source
  may have grown past a limit or come back under it.
- ontology_versions: the whole definition as one document per version; one open draft and one published per workspace.
- ontology_proposal_items: what extraction proposed, its evidence, and what a person made of it.
- ontology_bindings: the checked dataset version each published object type reads.
All three: RLS FORCE, composite tenant FKs, udcp_app may update only the columns that change; states move only through state_machine.transition.
- api_tokens: scope 'ontology'. Downgrade fails while a token with it exists (the old check rejects it): delete those first.
"""
from alembic import op

revision = "0042"
down_revision = "0041"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"
UUID = "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


def rls(table: str) -> str:
    return f"""
    alter table platform.{table} enable row level security;
    alter table platform.{table} force row level security;
    create policy tenant_isolation on platform.{table} using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    grant select, delete on platform.{table} to udcp_system;  -- retention and workspace purge
    """


def scopes(areas: str, most: int) -> str:
    entry = f"({areas}|datasets/{UUID})"
    return f"""
    alter table platform.api_tokens drop constraint api_tokens_scopes_check;
    alter table platform.api_tokens add constraint api_tokens_scopes_check check (scopes is null or (
      cardinality(scopes) between 1 and {most} and array_to_string(scopes, ',') ~ '^{entry}(,{entry})*$'));
    """


def upgrade() -> None:
    op.execute(f"""
    alter table platform.dataset_versions add column truncated boolean;
    alter table platform.dataset_versions add constraint dataset_versions_id_tenant unique (id, tenant_id);
    grant update (truncated) on platform.dataset_versions to udcp_app;

    create table platform.ontology_versions (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      version_no int not null check (version_no >= 1),
      state text not null default 'DRAFT' check (state in ('DRAFT', 'READY', 'PUBLISHED', 'RETIRED', 'DISCARDED')),
      definition jsonb not null check (jsonb_typeof(definition) = 'object' and octet_length(definition::text) <= 1048576),
      validation jsonb,
      row_version int not null default 1,
      created_by text not null,
      published_by text,
      published_at timestamptz,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      unique (tenant_id, version_no),
      unique (id, tenant_id)
    );
    create unique index ontology_versions_published on platform.ontology_versions (tenant_id) where state = 'PUBLISHED';
    create unique index ontology_versions_open on platform.ontology_versions (tenant_id) where state in ('DRAFT', 'READY');
    create trigger ontology_versions_guard_state before update of state on platform.ontology_versions
      for each row execute function platform.guard_state();
    {rls("ontology_versions")}
    grant select, insert, update (definition, validation, state, row_version, updated_at, published_by, published_at)
      on platform.ontology_versions to udcp_app;

    create table platform.ontology_proposal_items (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      ontology_version_id uuid not null,
      kind text not null check (kind in ('object', 'link', 'rule')),
      origin text not null check (origin in ('rule', 'ai')),
      proposed jsonb not null,
      final jsonb,
      evidence jsonb not null default '{{}}',
      state text not null default 'PROPOSED' check (state in ('PROPOSED', 'ACCEPTED', 'EDITED', 'REJECTED', 'SUPERSEDED')),
      row_version int not null default 1,
      decided_by text,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      foreign key (ontology_version_id, tenant_id) references platform.ontology_versions (id, tenant_id)
    );
    create index ontology_proposal_items_version on platform.ontology_proposal_items (ontology_version_id, state);
    create trigger ontology_proposal_items_guard_state before update of state on platform.ontology_proposal_items
      for each row execute function platform.guard_state();
    {rls("ontology_proposal_items")}
    grant select, insert, update (state, row_version, updated_at, decided_by, final) on platform.ontology_proposal_items to udcp_app;

    create table platform.ontology_bindings (
      tenant_id uuid not null references platform.tenants(id),
      object_type_id uuid not null,
      dataset_id uuid not null,
      dataset_version_id uuid not null,
      last_error_code text,
      checked_at timestamptz not null default now(),
      primary key (tenant_id, object_type_id),
      foreign key (dataset_id, tenant_id) references platform.datasets (id, tenant_id),
      foreign key (dataset_version_id, tenant_id) references platform.dataset_versions (id, tenant_id)
    );
    create index ontology_bindings_dataset on platform.ontology_bindings (dataset_id);
    create index ontology_bindings_version on platform.ontology_bindings (dataset_version_id);
    {rls("ontology_bindings")}
    grant select, insert, delete, update (dataset_version_id, last_error_code, checked_at) on platform.ontology_bindings to udcp_app;
    """ + scopes("datasets|pipelines|connections|briefs|assistant|ontology", 26))


def downgrade() -> None:
    op.execute(scopes("datasets|pipelines|connections|briefs|assistant", 25) + """
    drop table platform.ontology_bindings;
    drop table platform.ontology_proposal_items;
    drop table platform.ontology_versions;
    revoke update (truncated) on platform.dataset_versions from udcp_app;
    alter table platform.dataset_versions drop constraint dataset_versions_id_tenant;
    alter table platform.dataset_versions drop column truncated;
    """)
