"""API token scopes: a token may be limited to some API areas (roadmap phase 5).

scopes null = every workspace API the token's role allows (as before). Otherwise only paths under /api/v1/<scope>.
"""
from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None

LOOKUP = """
    create function platform.api_token_lookup(p_hash bytea)
    returns table (id uuid, tenant_id uuid, role text, created_by text, state text{extra})
    language plpgsql security definer set search_path = pg_catalog, platform as $$
    begin
      return query
        select k.id, k.tenant_id, case when m.role = 'viewer' then 'viewer' else k.role end, k.created_by, t.state{col}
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
"""


def upgrade() -> None:
    op.execute("""
    alter table platform.api_tokens add column scopes text[]
      check (scopes is null or (cardinality(scopes) between 1 and 5
             and scopes <@ array['datasets', 'pipelines', 'connections', 'briefs', 'assistant']));
    drop function platform.api_token_lookup(bytea);
    """ + LOOKUP.format(extra=", scopes text[]", col=", k.scopes"))


def downgrade() -> None:
    op.execute("drop function platform.api_token_lookup(bytea);" + LOOKUP.format(extra="", col="")
               + "alter table platform.api_tokens drop column scopes;")
