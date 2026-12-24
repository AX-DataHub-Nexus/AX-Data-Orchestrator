"""Workspace deletion: ACTIVE -> DELETION_SCHEDULED (7-day grace, owner can restore) -> DELETED (worker purge).

- tenants gets row_version/updated_at for transition() and tenant_id (= id) so the generic history row works.
- The API may move its own tenant's state (owner check in the API, state guard trigger here); the purge runs as udcp_system.
- keep_an_owner only protects ACTIVE workspaces, so the purge and account deletion can remove the last owner.
- memberships_of also lists scheduled workspaces (with state) so an owner can still find and restore one.
"""
from alembic import op

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"
OLD_MEMBERSHIPS_OF = """
    create function platform.memberships_of(p_sub text)
    returns table (tenant_id uuid, slug text, name text, role text)
    language sql stable security definer set search_path = pg_catalog, platform as $$
      select m.tenant_id, t.slug, t.name, m.role
        from platform.memberships m join platform.tenants t on t.id = m.tenant_id
       where m.user_sub = p_sub and t.state = 'ACTIVE'
       order by m.created_at
    $$;"""
OLD_KEEP_OWNER = """
    create or replace function platform.keep_an_owner() returns trigger language plpgsql as $$
    begin
      if old.role = 'owner' and not exists (
           select 1 from platform.memberships where tenant_id = old.tenant_id and role = 'owner') then
        raise exception 'tenant must keep at least one owner' using errcode = 'UT002';
      end if;
      return null;
    end $$;"""
GRANT_MEMBERSHIPS_OF = """
    revoke all on function platform.memberships_of(text) from public;
    grant execute on function platform.memberships_of(text) to udcp_app;"""


def upgrade() -> None:
    op.execute(f"""
    alter table platform.tenants
      add column tenant_id uuid generated always as (id) stored,
      add column row_version integer not null default 0,
      add column updated_at timestamptz not null default now(),
      add column delete_after timestamptz,
      drop constraint tenants_state_check,
      add constraint tenants_state_check check (state in ('ACTIVE', 'SUSPENDED', 'DELETION_SCHEDULED', 'DELETED'));
    create index tenants_purge_due on platform.tenants (delete_after) where state = 'DELETION_SCHEDULED';
    create trigger tenants_guard_state before update of state on platform.tenants
      for each row execute function platform.guard_state();
    grant update (state, row_version, updated_at, delete_after) on platform.tenants to udcp_app;
    create policy tenant_self_update on platform.tenants for update using (id = {TENANT}) with check (id = {TENANT});

    create or replace function platform.keep_an_owner() returns trigger language plpgsql as $$
    begin
      if old.role = 'owner' and not exists (
           select 1 from platform.memberships where tenant_id = old.tenant_id and role = 'owner')
         and exists (select 1 from platform.tenants where id = old.tenant_id and state = 'ACTIVE') then
        raise exception 'tenant must keep at least one owner' using errcode = 'UT002';
      end if;
      return null;
    end $$;

    drop function platform.memberships_of(text);
    create function platform.memberships_of(p_sub text)
    returns table (tenant_id uuid, slug text, name text, role text, state text, delete_after timestamptz)
    language sql stable security definer set search_path = pg_catalog, platform as $$
      select m.tenant_id, t.slug, t.name, m.role, t.state, t.delete_after
        from platform.memberships m join platform.tenants t on t.id = m.tenant_id
       where m.user_sub = p_sub and t.state in ('ACTIVE', 'DELETION_SCHEDULED')
       order by m.created_at
    $$;
    {GRANT_MEMBERSHIPS_OF}
    """)


def downgrade() -> None:
    op.execute(f"""
    drop function platform.memberships_of(text);
    {OLD_MEMBERSHIPS_OF}
    {GRANT_MEMBERSHIPS_OF}
    {OLD_KEEP_OWNER}
    drop policy tenant_self_update on platform.tenants;
    revoke update (state, row_version, updated_at, delete_after) on platform.tenants from udcp_app;
    drop trigger tenants_guard_state on platform.tenants;
    drop index platform.tenants_purge_due;
    alter table platform.tenants drop constraint tenants_state_check, drop column delete_after, drop column updated_at,
      drop column row_version, drop column tenant_id,
      add constraint tenants_state_check check (state in ('ACTIVE', 'SUSPENDED', 'DELETING'));
    """)
