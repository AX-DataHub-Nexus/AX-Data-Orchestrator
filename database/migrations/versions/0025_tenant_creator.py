"""Workspace cap counts what a person created, not only what they own (review 2026-12-28).

Before, adding a co-owner and stepping down to admin freed a slot, so one person could make workspaces without end.
tenants.created_by is set by provision_tenant; created_count(sub) counts the ones not yet purged (the purge nulls it).
"""
from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.tenants add column created_by text;
    -- the backfill reads every tenant: lift FORCE inside this transaction only (we are the owner), else current_tenant()
    -- raises "tenant context missing" on a fresh DB (P0 finding 2026-12-28)
    alter table platform.tenants no force row level security;
    alter table platform.memberships no force row level security;
    update platform.tenants t set created_by = m.user_sub from platform.memberships m
      where m.tenant_id = t.id and m.role = 'owner' and t.state <> 'DELETED'
        and m.created_at = (select min(created_at) from platform.memberships x where x.tenant_id = t.id and x.role = 'owner');
    alter table platform.tenants force row level security;
    alter table platform.memberships force row level security;
    create index tenants_created_by on platform.tenants (created_by) where created_by is not null;

    create or replace function platform.provision_tenant(p_slug text, p_name text, p_sub text, p_email text) returns uuid
    language plpgsql security definer set search_path = pg_catalog, platform as $$
    declare t uuid;
    begin
      if p_sub is null or length(p_sub) = 0 then
        raise exception 'subject required' using errcode = '22023';
      end if;
      if length(p_name) not between 1 and 100 then
        raise exception 'invalid tenant name' using errcode = '22023';
      end if;
      insert into platform.tenants (slug, name, created_by) values (p_slug, p_name, p_sub) returning id into t;
      insert into platform.memberships (tenant_id, user_sub, role, email) values (t, p_sub, 'owner', lower(p_email));
      return t;
    end $$;

    create function platform.created_count(p_sub text) returns bigint
    language sql stable security definer set search_path = pg_catalog, platform as $$
      select count(*) from platform.tenants where created_by = p_sub and state <> 'DELETED'
    $$;
    revoke all on function platform.created_count(text) from public;
    grant execute on function platform.created_count(text) to udcp_app;
    """)


def downgrade() -> None:
    op.execute("""
    drop function platform.created_count(text);
    create or replace function platform.provision_tenant(p_slug text, p_name text, p_sub text, p_email text) returns uuid
    language plpgsql security definer set search_path = pg_catalog, platform as $$
    declare t uuid;
    begin
      if p_sub is null or length(p_sub) = 0 then
        raise exception 'subject required' using errcode = '22023';
      end if;
      if length(p_name) not between 1 and 100 then
        raise exception 'invalid tenant name' using errcode = '22023';
      end if;
      insert into platform.tenants (slug, name) values (p_slug, p_name) returning id into t;
      insert into platform.memberships (tenant_id, user_sub, role, email) values (t, p_sub, 'owner', lower(p_email));
      return t;
    end $$;
    drop index platform.tenants_created_by;
    alter table platform.tenants drop column created_by;
    """)
