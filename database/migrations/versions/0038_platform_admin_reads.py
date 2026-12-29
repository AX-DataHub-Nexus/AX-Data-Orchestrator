"""Platform-operator console reads (ADR-0017).

The API connects as udcp_app under RLS FORCE, so it cannot read across workspaces. These SECURITY DEFINER functions,
owned by the NOLOGIN owner role, return only what the /admin page shows: per-workspace aggregates, recent sign-ups and
job counts. The API calls them only for people on UDCP_PLATFORM_ADMINS (udcp/platform_admin.py); the DB trusts the API
for identity, as with memberships_of. Nothing here writes. udcp_system stays out of the request path.
The owner already reads tenants, memberships, dataset_versions and consents (0003, 0032, 0034); jobs gets a SELECT
policy for the owner here, which only definer functions use (the owner cannot log in).
"""
from alembic import op

revision = "0038"
down_revision = "0037"
branch_labels = None
depends_on = None

FUNCS = ("platform.admin_tenants()", "platform.admin_signups(timestamptz)", "platform.admin_jobs(timestamptz)")


def upgrade() -> None:
    op.execute("""
    create policy owner_admin_read on platform.jobs for select to udcp_owner using (true);

    create function platform.admin_tenants()
    returns table (id uuid, slug text, state text, created_at timestamptz, owner_email text, members bigint, bytes bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select t.id, t.slug, t.state, t.created_at,
             (select m.email from platform.memberships m where m.tenant_id = t.id and m.user_sub = t.created_by),
             (select count(*) from platform.memberships m where m.tenant_id = t.id),
             coalesce((select sum(v.bytes) from platform.dataset_versions v where v.tenant_id = t.id), 0)::bigint
        from platform.tenants t where t.state <> 'DELETED' order by t.created_at desc limit 500
    $$;

    -- a person signs up when they first accept the terms; email is from any membership of theirs (null before one)
    create function platform.admin_signups(p_since timestamptz)
    returns table (user_sub text, signed_up_at timestamptz, email text, workspaces bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select c.user_sub, c.first,
             (select m.email from platform.memberships m where m.user_sub = c.user_sub and m.email is not null
               order by m.created_at desc limit 1),
             (select count(*) from platform.tenants t where t.created_by = c.user_sub and t.state <> 'DELETED')
        from (select user_sub, min(accepted_at) as first from platform.consents where doc = 'terms' group by user_sub) c
       where c.first > p_since order by c.first desc limit 200
    $$;

    create function platform.admin_jobs(p_since timestamptz) returns table (kind text, state text, n bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select kind, state, count(*) from platform.jobs where updated_at > p_since group by kind, state order by kind, state
    $$;
    """ + "".join(f"\n    revoke all on function {f} from public;\n    grant execute on function {f} to udcp_app;"
                  for f in FUNCS))


def downgrade() -> None:
    op.execute("".join(f"drop function {f};\n" for f in FUNCS) + "drop policy owner_admin_read on platform.jobs;")
