"""Operator console v3 (ADR-0017): backup marks in Postgres, blocks that reach API tokens, and faster console reads.

- platform.ops_marks: when the last backup and restore check succeeded. scripts/backup.py writes it as udcp_backup
  through ops_mark(); the console reads it through admin_ops_marks(). The Valkey keys are not visible across hosts.
- account_block() also revokes the person's API tokens; api_token_lookup() refuses a creator with a live block, by id
  or email, so a cleanup that failed half way cannot leave a token open.
- admin_member_block(): the live block on one person, without reading the whole list (capped at 200).
- admin_audit, admin_jobs_list: plpgsql with force_custom_plan. A SQL function is planned without its arguments, so
  `p_x is null or ...` never used an index (400k events: 59 s, a nested loop over workspaces). Their total stops at 10001.
- admin_tenants() and admin_signups() (0038) have no caller left: udcp_app loses EXECUTE.
0040 stays as it was; downgrade restores its versions.
"""
from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None

GRANTS = ("platform.admin_ops_marks()", "platform.admin_member_block(text, text)",
          "platform.admin_actions_list(int, int, boolean)", "platform.admin_state_history(text, uuid, int, uuid)")
UNUSED = ("platform.admin_tenants()", "platform.admin_signups(timestamptz)")

LOOKUP = """
    create or replace function platform.api_token_lookup(p_hash bytea)
    returns table (id uuid, tenant_id uuid, role text, created_by text, state text, scopes text[])
    language plpgsql security definer set search_path = pg_catalog, platform, pg_temp as $$
    begin
      return query
        select k.id, k.tenant_id, case when m.role = 'viewer' then 'viewer' else k.role end, k.created_by, t.state, k.scopes
          from platform.api_tokens k
          join platform.memberships m on m.tenant_id = k.tenant_id and m.user_sub = k.created_by
          join platform.tenants t on t.id = k.tenant_id
         where k.token_hash = p_hash and k.revoked_at is null and k.expires_at > now()%s;
      -- shortcut: last use is kept to the hour, so a busy token writes at most once an hour
      %supdate platform.api_tokens set last_used_at = now()
       where token_hash = p_hash and (last_used_at is null or last_used_at < now() - interval '1 hour');%s
    end $$;
"""

NEW = r"""
    create table platform.ops_marks (
      kind text primary key check (kind in ('backup', 'restore_check')),
      at timestamptz not null
    );
    alter table platform.ops_marks enable row level security;
    alter table platform.ops_marks force row level security;
    create policy owner_all on platform.ops_marks for all to udcp_owner using (true) with check (true);

    create function platform.ops_mark(p_kind text) returns void
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      insert into platform.ops_marks (kind, at) values (p_kind, now())
      on conflict (kind) do update set at = excluded.at
    $$;
    revoke all on function platform.ops_mark(text) from public;
    do $$ begin
      if exists (select from pg_roles where rolname = 'udcp_backup') then
        grant execute on function platform.ops_mark(text) to udcp_backup;
      end if;
    end $$;

    create function platform.admin_ops_marks() returns table (kind text, at timestamptz)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select kind, at from platform.ops_marks
    $$;

    create or replace function platform.account_block(p_sub text, p_email text, p_reason text, p_tenant uuid) returns boolean
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      with i as (insert into platform.account_blocks (user_sub, email, reason, tenant_id)
                 values (p_sub, lower(p_email), p_reason, p_tenant)
                 on conflict (user_sub) where lifted_at is null do nothing returning 1),
           k as (update platform.api_tokens set revoked_at = now() where created_by = p_sub and revoked_at is null)
      select exists (select 1 from i)
    $$;

    -- by_email: the block is on another account with the same address
    create function platform.admin_member_block(p_sub text, p_email text)
    returns table (id bigint, reason text, created_at timestamptz, by_email boolean)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select id, reason, created_at, user_sub <> p_sub from platform.account_blocks
       where lifted_at is null and (user_sub = p_sub or email = lower(p_email))
       order by (user_sub = p_sub) desc, id desc limit 1
    $$;

    drop function platform.admin_actions_list(int, int);
    create function platform.admin_actions_list(p_limit int, p_offset int, p_acts_only boolean)
    returns table (id bigint, at timestamptz, operator_sub text, action text, target_type text, target_id text,
                   detail jsonb, trace_id text, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select id, at, operator_sub, action, target_type, target_id, detail, trace_id, count(*) over ()
        from platform.admin_actions where not p_acts_only or action !~ '\.(listed|viewed)$'
       order by id desc limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    drop function platform.admin_state_history(text, uuid, int);
    create function platform.admin_state_history(p_entity text, p_id uuid, p_limit int, p_tid uuid)
    returns table (from_state text, to_state text, reason_code text, reason_text text, actor_type text, actor_id text,
                   created_at timestamptz)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select from_state, to_state, reason_code, reason_text, actor_type, actor_id, created_at
        from platform.state_transitions where tenant_id = p_tid and entity_type = p_entity and entity_id = p_id
       order by id desc limit least(greatest(p_limit, 1), 200)
    $$;

    create or replace function platform.admin_signups_daily(p_days int) returns table (day date, n bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      with p as (select (min(accepted_at) at time zone 'Asia/Seoul')::date as d from platform.consents where doc = 'terms'
                 group by user_sub), c as (select d, count(*) as n from p group by d)
      select g::date, coalesce(c.n, 0)
        from generate_series((now() at time zone 'Asia/Seoul')::date - (least(greatest(p_days, 1), 90) - 1),
                             (now() at time zone 'Asia/Seoul')::date, interval '1 day') g left join c on c.d = g::date
       order by 1
    $$;

    create or replace function platform.admin_workspaces(p_q text, p_state text, p_sort text, p_desc boolean, p_limit int,
                                                         p_offset int)
    returns table (id uuid, slug text, name text, state text, created_at timestamptz, owner_email text, members bigint,
                   bytes bigint, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      with x as (
        select t.id, t.slug, t.name, t.state, t.created_at, o.email as owner_email, coalesce(m.n, 0) as members,
               coalesce(v.bytes, 0)::bigint as bytes
          from platform.tenants t
          left join platform.memberships o on o.tenant_id = t.id and o.user_sub = t.created_by
          left join (select tenant_id, count(*) as n from platform.memberships group by tenant_id) m on m.tenant_id = t.id
          left join (select tenant_id, sum(bytes) as bytes from platform.dataset_versions group by tenant_id) v
                 on v.tenant_id = t.id
         where t.state <> 'DELETED'
      )
      select x.*, count(*) over () from x
       where (p_q is null or x.slug ilike '%' || p_q || '%' escape '\' or x.name ilike '%' || p_q || '%' escape '\'
              or x.owner_email ilike '%' || p_q || '%' escape '\')
         and (p_state is null or x.state = p_state)
       order by case when p_sort = 'slug' and not p_desc then x.slug end asc,
                case when p_sort = 'slug' and p_desc then x.slug end desc,
                case when p_sort = 'members' and not p_desc then x.members end asc,
                case when p_sort = 'members' and p_desc then x.members end desc,
                case when p_sort = 'bytes' and not p_desc then x.bytes end asc,
                case when p_sort = 'bytes' and p_desc then x.bytes end desc,
                case when p_sort = 'created_at' and not p_desc then x.created_at end asc,
                x.created_at desc, x.id
       limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create or replace function platform.admin_usage(p_month date, p_sort text, p_desc boolean, p_limit int, p_offset int)
    returns table (id uuid, slug text, state text, bytes bigint, jobs bigint, ai_messages bigint, ai_tokens bigint,
                   egress_bytes bigint, r2_class_a bigint, r2_class_b bigint, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      with x as (
        select t.id, t.slug, t.state, coalesce(v.bytes, 0)::bigint as bytes, coalesce(j.n, 0) as jobs,
               coalesce(u.messages, 0)::bigint as ai_messages,
               coalesce(u.input_tokens + u.output_tokens, 0)::bigint as ai_tokens,
               coalesce(f.egress_bytes, 0)::bigint as egress_bytes, coalesce(f.r2_class_a, 0)::bigint as r2_class_a,
               coalesce(f.r2_class_b, 0)::bigint as r2_class_b
          from platform.tenants t
          left join (select tenant_id, sum(bytes) as bytes from platform.dataset_versions group by tenant_id) v
                 on v.tenant_id = t.id
          left join (select tenant_id, count(*) as n from platform.jobs
                      where created_at >= p_month and created_at < p_month + interval '1 month' group by tenant_id) j
                 on j.tenant_id = t.id
          left join platform.ai_usage u on u.tenant_id = t.id and u.month = p_month
          left join (select subject, sum(used) filter (where counter = 'egress_bytes') as egress_bytes,
                            sum(used) filter (where counter = 'r2_class_a') as r2_class_a,
                            sum(used) filter (where counter = 'r2_class_b') as r2_class_b
                       from platform.free_usage where month = to_char(p_month, 'YYYYMM') and scope = 'tenant'
                      group by subject) f on f.subject = t.id::text
         where t.state <> 'DELETED'
      )
      select x.*, count(*) over () from x
       order by (case p_sort when 'bytes' then x.bytes when 'jobs' then x.jobs when 'ai_messages' then x.ai_messages
                  when 'ai_tokens' then x.ai_tokens when 'r2_class_a' then x.r2_class_a when 'r2_class_b' then x.r2_class_b
                  else x.egress_bytes end) * (case when p_desc then -1 else 1 end), x.slug
       limit least(greatest(p_limit, 1), 5000) offset greatest(p_offset, 0)
    $$;

    -- error_code only (worker.py puts the code there); never payloads, results or messages
    create or replace function platform.admin_jobs_list(p_states text[], p_kind text, p_tenant uuid, p_limit int, p_offset int)
    returns table (id uuid, tenant_id uuid, slug text, kind text, state text, attempt int, max_attempts int,
                   error_code text, created_at timestamptz, updated_at timestamptz, total bigint)
    language plpgsql stable security definer set search_path = pg_catalog, platform, pg_temp
    set plan_cache_mode = force_custom_plan as $$
    begin
      return query
      select j.id, j.tenant_id, t.slug, j.kind, j.state, j.attempt, j.max_attempts, j.result ->> 'error_code',
             j.created_at, j.updated_at,
             (select count(*) from (select 1 from platform.jobs c
               where (p_states is null or c.state = any(p_states)) and (p_kind is null or c.kind = p_kind)
                 and (p_tenant is null or c.tenant_id = p_tenant) limit 10001) n)
        from platform.jobs j join platform.tenants t on t.id = j.tenant_id
       where (p_states is null or j.state = any(p_states)) and (p_kind is null or j.kind = p_kind)
         and (p_tenant is null or j.tenant_id = p_tenant)
       order by j.updated_at desc, j.id limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0);
    end $$;

    create or replace function platform.admin_audit(p_tenant uuid, p_action text, p_actor text, p_since timestamptz,
                                                    p_until timestamptz, p_limit int, p_offset int)
    returns table (id bigint, tenant_id uuid, slug text, seq bigint, occurred_at timestamptz, actor_sub text, action text,
                   target_type text, target_id text, detail jsonb, trace_id text, total bigint)
    language plpgsql stable security definer set search_path = pg_catalog, platform, pg_temp
    set plan_cache_mode = force_custom_plan as $$
    begin
      return query
      select e.id, e.tenant_id, t.slug, e.seq, e.occurred_at, e.actor_sub, e.action, e.target_type, e.target_id,
             e.detail, e.trace_id,
             (select count(*) from (select 1 from audit.audit_events c
               where (p_tenant is null or c.tenant_id = p_tenant)
                 and (p_action is null or c.action like p_action || '%')
                 and (p_actor is null or c.actor_sub = p_actor)
                 and (p_since is null or c.occurred_at >= p_since) and (p_until is null or c.occurred_at < p_until)
               limit 10001) n)
        from audit.audit_events e join platform.tenants t on t.id = e.tenant_id
       where (p_tenant is null or e.tenant_id = p_tenant)
         and (p_action is null or e.action like p_action || '%')
         and (p_actor is null or e.actor_sub = p_actor)
         and (p_since is null or e.occurred_at >= p_since) and (p_until is null or e.occurred_at < p_until)
       order by e.occurred_at desc, e.id desc limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0);
    end $$;
"""

# 0039's and 0040's versions, word for word
OLD = r"""
    create or replace function platform.account_block(p_sub text, p_email text, p_reason text, p_tenant uuid) returns boolean
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      with i as (insert into platform.account_blocks (user_sub, email, reason, tenant_id)
                 values (p_sub, lower(p_email), p_reason, p_tenant)
                 on conflict (user_sub) where lifted_at is null do nothing returning 1)
      select exists (select 1 from i)
    $$;

    create or replace function platform.admin_signups_daily(p_days int) returns table (day date, n bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      with p as (select (min(accepted_at) at time zone 'UTC')::date as d from platform.consents where doc = 'terms'
                 group by user_sub)
      select g::date, (select count(*) from p where p.d = g::date)
        from generate_series((now() at time zone 'UTC')::date - (least(greatest(p_days, 1), 90) - 1),
                             (now() at time zone 'UTC')::date, interval '1 day') g
       order by 1
    $$;

    create or replace function platform.admin_workspaces(p_q text, p_state text, p_sort text, p_desc boolean, p_limit int, p_offset int)
    returns table (id uuid, slug text, name text, state text, created_at timestamptz, owner_email text, members bigint,
                   bytes bigint, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      with x as (
        select t.id, t.slug, t.name, t.state, t.created_at,
               (select m.email from platform.memberships m where m.tenant_id = t.id and m.user_sub = t.created_by) as owner_email,
               (select count(*) from platform.memberships m where m.tenant_id = t.id) as members,
               coalesce((select sum(v.bytes) from platform.dataset_versions v where v.tenant_id = t.id), 0)::bigint as bytes
          from platform.tenants t where t.state <> 'DELETED'
      )
      select x.*, count(*) over () from x
       where (p_q is null or x.slug ilike '%' || p_q || '%' escape '\' or x.name ilike '%' || p_q || '%' escape '\'
              or x.owner_email ilike '%' || p_q || '%' escape '\')
         and (p_state is null or x.state = p_state)
       order by case when p_sort = 'slug' and not p_desc then x.slug end asc,
                case when p_sort = 'slug' and p_desc then x.slug end desc,
                case when p_sort = 'members' and not p_desc then x.members end asc,
                case when p_sort = 'members' and p_desc then x.members end desc,
                case when p_sort = 'bytes' and not p_desc then x.bytes end asc,
                case when p_sort = 'bytes' and p_desc then x.bytes end desc,
                case when p_sort = 'created_at' and not p_desc then x.created_at end asc,
                x.created_at desc, x.id
       limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create or replace function platform.admin_usage(p_month date, p_sort text, p_desc boolean, p_limit int, p_offset int)
    returns table (id uuid, slug text, state text, bytes bigint, jobs bigint, ai_messages bigint, ai_tokens bigint,
                   egress_bytes bigint, r2_class_a bigint, r2_class_b bigint, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      with f as (
        select subject, counter, used from platform.free_usage
         where month = to_char(p_month, 'YYYYMM') and scope = 'tenant'
      ), x as (
        select t.id, t.slug, t.state,
               coalesce((select sum(v.bytes) from platform.dataset_versions v where v.tenant_id = t.id), 0)::bigint as bytes,
               (select count(*) from platform.jobs j where j.tenant_id = t.id and j.created_at >= p_month
                  and j.created_at < p_month + interval '1 month') as jobs,
               coalesce((select u.messages from platform.ai_usage u where u.tenant_id = t.id and u.month = p_month), 0)::bigint as ai_messages,
               coalesce((select u.input_tokens + u.output_tokens from platform.ai_usage u where u.tenant_id = t.id
                           and u.month = p_month), 0)::bigint as ai_tokens,
               coalesce((select used from f where f.subject = t.id::text and f.counter = 'egress_bytes'), 0)::bigint as egress_bytes,
               coalesce((select used from f where f.subject = t.id::text and f.counter = 'r2_class_a'), 0)::bigint as r2_class_a,
               coalesce((select used from f where f.subject = t.id::text and f.counter = 'r2_class_b'), 0)::bigint as r2_class_b
          from platform.tenants t where t.state <> 'DELETED'
      )
      select x.*, count(*) over () from x
       order by (case p_sort when 'bytes' then x.bytes when 'jobs' then x.jobs when 'ai_messages' then x.ai_messages
                  when 'ai_tokens' then x.ai_tokens when 'r2_class_a' then x.r2_class_a when 'r2_class_b' then x.r2_class_b
                  else x.egress_bytes end) * (case when p_desc then -1 else 1 end), x.slug
       limit least(greatest(p_limit, 1), 5000) offset greatest(p_offset, 0)
    $$;

    create or replace function platform.admin_jobs_list(p_states text[], p_kind text, p_tenant uuid, p_limit int, p_offset int)
    returns table (id uuid, tenant_id uuid, slug text, kind text, state text, attempt int, max_attempts int,
                   error_code text, created_at timestamptz, updated_at timestamptz, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select j.id, j.tenant_id, t.slug, j.kind, j.state, j.attempt, j.max_attempts, j.result ->> 'error_code',
             j.created_at, j.updated_at, count(*) over ()
        from platform.jobs j join platform.tenants t on t.id = j.tenant_id
       where (p_states is null or j.state = any(p_states)) and (p_kind is null or j.kind = p_kind)
         and (p_tenant is null or j.tenant_id = p_tenant)
       order by j.updated_at desc, j.id limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create or replace function platform.admin_audit(p_tenant uuid, p_action text, p_actor text, p_since timestamptz,
                                         p_until timestamptz, p_limit int, p_offset int)
    returns table (id bigint, tenant_id uuid, slug text, seq bigint, occurred_at timestamptz, actor_sub text, action text,
                   target_type text, target_id text, detail jsonb, trace_id text, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select e.id, e.tenant_id, t.slug, e.seq, e.occurred_at, e.actor_sub, e.action, e.target_type, e.target_id,
             e.detail, e.trace_id, count(*) over ()
        from audit.audit_events e join platform.tenants t on t.id = e.tenant_id
       where (p_tenant is null or e.tenant_id = p_tenant)
         and (p_action is null or e.action like p_action || '%')
         and (p_actor is null or e.actor_sub = p_actor)
         and (p_since is null or e.occurred_at >= p_since) and (p_until is null or e.occurred_at < p_until)
       order by e.occurred_at desc, e.id desc limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create function platform.admin_actions_list(p_limit int, p_offset int)
    returns table (id bigint, at timestamptz, operator_sub text, action text, target_type text, target_id text,
                   detail jsonb, trace_id text, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select id, at, operator_sub, action, target_type, target_id, detail, trace_id, count(*) over ()
        from platform.admin_actions order by id desc limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create function platform.admin_state_history(p_entity text, p_id uuid, p_limit int)
    returns table (from_state text, to_state text, reason_code text, reason_text text, actor_type text, actor_id text,
                   created_at timestamptz)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select from_state, to_state, reason_code, reason_text, actor_type, actor_id, created_at
        from platform.state_transitions where entity_type = p_entity and entity_id = p_id
       order by id desc limit least(greatest(p_limit, 1), 200)
    $$;
"""
OLD_GRANTS = ("platform.admin_actions_list(int, int)", "platform.admin_state_history(text, uuid, int)")


def _grant(funcs) -> str:
    return "".join(f"revoke all on function {f} from public;\ngrant execute on function {f} to udcp_app;\n" for f in funcs)


def upgrade() -> None:
    op.execute(NEW)
    op.execute(LOOKUP % ("\n           and not platform.account_blocked(k.created_by, m.email)", "if found then\n        ",
                  "\n      end if;"))
    op.execute(_grant(GRANTS) + "".join(f"revoke execute on function {f} from udcp_app;\n" for f in UNUSED))


def downgrade() -> None:
    op.execute("".join(f"drop function {f};\n" for f in GRANTS) + "drop function platform.ops_mark(text);\n"
        "drop table platform.ops_marks;\n")
    op.execute(OLD)
    op.execute(LOOKUP % ("", "", ""))
    op.execute(_grant(OLD_GRANTS) + "".join(f"grant execute on function {f} to udcp_app;\n" for f in UNUSED))
