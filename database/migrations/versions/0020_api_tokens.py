"""Workspace API tokens (P1): scripts and other servers call the API without a browser session.

- Only the SHA-256 of a token is stored (tokens are 256-bit random, so a fast hash is enough); it is shown once.
- A token acts as editor or viewer, never owner/admin: it cannot manage members, keys or credits.
- api_token_lookup is the one doorway before a tenant is known: it returns a token only while it is unrevoked,
  unexpired and its creator is still a member of the workspace; the role is capped by the creator's current role.
"""
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"


def upgrade() -> None:
    op.execute(f"""
    create table platform.api_tokens (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      name text not null check (length(name) between 1 and 60),
      role text not null check (role in ('editor', 'viewer')),
      token_hash bytea not null unique check (length(token_hash) = 32),
      prefix text not null,
      created_by text not null,
      created_at timestamptz not null default now(),
      expires_at timestamptz not null,
      last_used_at timestamptz,
      revoked_at timestamptz,
      check (expires_at > created_at and expires_at <= created_at + interval '366 days')
    );
    alter table platform.api_tokens enable row level security;
    alter table platform.api_tokens force row level security;
    create policy tenant_isolation on platform.api_tokens using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    create index api_tokens_tenant on platform.api_tokens (tenant_id, created_at desc);
    grant select, insert on platform.api_tokens to udcp_app;
    grant update (revoked_at) on platform.api_tokens to udcp_app;
    grant select, delete on platform.api_tokens to udcp_system;

    -- owner-only doorway for the lookup below (udcp_owner is NOLOGIN; see 0003)
    create policy owner_lookup on platform.api_tokens for select to udcp_owner using (true);
    create policy owner_touch on platform.api_tokens for update to udcp_owner using (true) with check (true);

    create function platform.api_token_lookup(p_hash bytea)
    returns table (id uuid, tenant_id uuid, role text, created_by text, state text)
    language plpgsql security definer set search_path = pg_catalog, platform as $$
    begin
      return query
        select k.id, k.tenant_id, case when m.role = 'viewer' then 'viewer' else k.role end, k.created_by, t.state
          from platform.api_tokens k
          join platform.memberships m on m.tenant_id = k.tenant_id and m.user_sub = k.created_by
          join platform.tenants t on t.id = k.tenant_id
         where k.token_hash = p_hash and k.revoked_at is null and k.expires_at > now();
      -- shortcut: last use is kept to the hour, so a busy token writes at most once an hour
      update platform.api_tokens set last_used_at = now()
       where token_hash = p_hash and (last_used_at is null or last_used_at < now() - interval '1 hour');
    end $$;
    revoke all on function platform.api_token_lookup(bytea) from public;
    grant execute on function platform.api_token_lookup(bytea) to udcp_app;
    """)


def downgrade() -> None:
    op.execute("drop function platform.api_token_lookup(bytea); drop table platform.api_tokens;")
