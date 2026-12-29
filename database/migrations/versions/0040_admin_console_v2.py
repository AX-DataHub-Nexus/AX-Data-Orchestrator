"""Operator console v2 (ADR-0017 amended): paginated cross-workspace reads and the operator's own audit trail.

Same pattern as 0038: SECURITY DEFINER functions owned by the NOLOGIN owner role, search_path pinned, EXECUTE for
udcp_app only, each returning just the columns the /admin pages show and at most 200 rows a page (usage: 5000, for
its CSV). The API calls them only for the operator (udcp/platform_admin.py). udcp_system stays out of the request path.

- platform.admin_actions: what the operator did or opened (member detail reads, suspend/resume, session revokes,
  blocks, job cancels). Platform-level, not per workspace: a read of a person has no workspace to put it in. Append
  only through admin_log(); no function updates or deletes it.
- The owner gets SELECT policies on the tables the detail pages count (audit events, state history, datasets,
  pipelines, AI usage, credits); only definer functions use them, the owner cannot log in.
"""
from alembic import op

revision = "0040"
down_revision = "0038"
branch_labels = None
depends_on = None

READ = ("audit.audit_events", "platform.state_transitions", "platform.datasets", "platform.pipelines",
        "platform.ai_usage", "platform.credit_balances")

FUNCS = (
    "platform.admin_log(text, text, text, text, jsonb, text)",
    "platform.admin_actions_list(int, int)",
    "platform.admin_kpis()",
    "platform.admin_signups_daily(int)",
    "platform.admin_members(text, timestamptz, timestamptz, boolean, text[], text, boolean, int, int)",
    "platform.admin_member_workspaces(text)",
    "platform.admin_member_consents(text)",
    "platform.admin_member_audit(text, int)",
    "platform.admin_workspaces(text, text, text, boolean, int, int)",
    "platform.admin_workspace(uuid)",
    "platform.admin_workspace_members(uuid)",
    "platform.admin_state_history(text, uuid, int)",
    "platform.admin_usage(date, text, boolean, int, int)",
    "platform.admin_jobs_list(text[], text, uuid, int, int)",
    "platform.admin_job(uuid)",
    "platform.admin_audit(uuid, text, text, timestamptz, timestamptz, int, int)",
    "platform.admin_waitlist(int, int)",
    "platform.admin_signup_allow()",
    "platform.admin_migration_head()",
)

DEF = "security definer set search_path = pg_catalog, platform, pg_temp"


def upgrade() -> None:
    op.execute("".join(f"\n    create policy owner_admin_read on {t} for select to udcp_owner using (true);" for t in READ))
    op.execute(f"""
    create index audit_events_actor on audit.audit_events (actor_sub, occurred_at desc);

    create table platform.admin_actions (
      id bigint generated always as identity primary key,
      at timestamptz not null default now(),
      operator_sub text not null check (length(operator_sub) between 1 and 255),
      action text not null check (action ~ '^[a-z_]+\\.[a-z_]+$'),
      target_type text check (length(target_type) <= 40),
      target_id text check (length(target_id) <= 255),
      detail jsonb not null default '{{}}',
      trace_id text check (length(trace_id) <= 100)
    );
    create index admin_actions_at on platform.admin_actions (at desc);
    alter table platform.admin_actions enable row level security;
    alter table platform.admin_actions force row level security;
    create policy owner_all on platform.admin_actions for all to udcp_owner using (true) with check (true);

    create function platform.admin_log(p_op text, p_action text, p_tt text, p_tid text, p_detail jsonb, p_trace text)
    returns void language sql {DEF} as $$
      insert into platform.admin_actions (operator_sub, action, target_type, target_id, detail, trace_id)
      values (p_op, p_action, p_tt, p_tid, coalesce(p_detail, '{{}}'), p_trace)
    $$;

    create function platform.admin_actions_list(p_limit int, p_offset int)
    returns table (id bigint, at timestamptz, operator_sub text, action text, target_type text, target_id text,
                   detail jsonb, trace_id text, total bigint)
    language sql stable {DEF} as $$
      select id, at, operator_sub, action, target_type, target_id, detail, trace_id, count(*) over ()
        from platform.admin_actions order by id desc limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    -- a person = first terms consent (0034); invited people consent too, so this counts everyone who signed up
    create function platform.admin_kpis()
    returns table (members bigint, new_7d bigint, new_30d bigint, workspaces bigint, workspaces_active bigint,
                   workspaces_used_7d bigint, failed_24h bigint, failed_prev_7d bigint)
    language sql stable {DEF} as $$
      with p as (select min(accepted_at) as first from platform.consents where doc = 'terms' group by user_sub)
      select (select count(*) from p),
             (select count(*) from p where first > now() - interval '7 days'),
             (select count(*) from p where first > now() - interval '30 days'),
             (select count(*) from platform.tenants where state <> 'DELETED'),
             (select count(*) from platform.tenants where state = 'ACTIVE'),
             (select count(distinct tenant_id) from platform.jobs where created_at > now() - interval '7 days'),
             (select count(*) from platform.jobs where state in ('FAILED', 'TIMEOUT') and updated_at > now() - interval '1 day'),
             (select count(*) from platform.jobs where state in ('FAILED', 'TIMEOUT')
                and updated_at between now() - interval '8 days' and now() - interval '1 day')
    $$;

    create function platform.admin_signups_daily(p_days int) returns table (day date, n bigint)
    language sql stable {DEF} as $$
      with p as (select (min(accepted_at) at time zone 'UTC')::date as d from platform.consents where doc = 'terms'
                 group by user_sub)
      select g::date, (select count(*) from p where p.d = g::date)
        from generate_series((now() at time zone 'UTC')::date - (least(greatest(p_days, 1), 90) - 1),
                             (now() at time zone 'UTC')::date, interval '1 day') g
       order by 1
    $$;

    create function platform.admin_members(p_q text, p_since timestamptz, p_until timestamptz, p_has_ws boolean,
                                           p_subs text[], p_sort text, p_desc boolean, p_limit int, p_offset int)
    returns table (user_sub text, email text, signed_up_at timestamptz, workspaces bigint, total bigint)
    language sql stable {DEF} as $$
      with people as (
        select c.user_sub, min(c.accepted_at) as first from platform.consents c where c.doc = 'terms' group by c.user_sub
      ), x as (
        select p.user_sub, p.first,
               (select m.email from platform.memberships m where m.user_sub = p.user_sub and m.email is not null
                 order by m.created_at desc limit 1) as email,
               (select count(*) from platform.memberships m where m.user_sub = p.user_sub) as ws
          from people p
      )
      select x.user_sub, x.email, x.first, x.ws, count(*) over () from x
       where (p_q is null or x.email ilike '%' || p_q || '%' escape '\\' or x.user_sub = p_q)
         and (p_since is null or x.first >= p_since) and (p_until is null or x.first < p_until)
         and (p_has_ws is null or (x.ws > 0) = p_has_ws)
         and (p_subs is null or x.user_sub = any(p_subs))
       order by case when p_sort = 'email' and not p_desc then x.email end asc nulls last,
                case when p_sort = 'email' and p_desc then x.email end desc nulls last,
                case when p_sort = 'workspaces' and not p_desc then x.ws end asc,
                case when p_sort = 'workspaces' and p_desc then x.ws end desc,
                case when p_sort = 'signed_up_at' and not p_desc then x.first end asc,
                x.first desc, x.user_sub
       limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create function platform.admin_member_workspaces(p_sub text)
    returns table (tenant_id uuid, slug text, name text, state text, role text, joined_at timestamptz)
    language sql stable {DEF} as $$
      select t.id, t.slug, t.name, t.state, m.role, m.created_at
        from platform.memberships m join platform.tenants t on t.id = m.tenant_id
       where m.user_sub = p_sub order by m.created_at
    $$;

    create function platform.admin_member_consents(p_sub text)
    returns table (doc text, version text, accepted_at timestamptz)
    language sql stable {DEF} as $$
      select doc, version, accepted_at from platform.consents where user_sub = p_sub order by accepted_at desc limit 50
    $$;

    create function platform.admin_member_audit(p_sub text, p_limit int)
    returns table (tenant_id uuid, slug text, seq bigint, occurred_at timestamptz, action text, target_type text,
                   target_id text, trace_id text)
    language sql stable {DEF} as $$
      select e.tenant_id, t.slug, e.seq, e.occurred_at, e.action, e.target_type, e.target_id, e.trace_id
        from audit.audit_events e join platform.tenants t on t.id = e.tenant_id
       where e.actor_sub = p_sub order by e.occurred_at desc limit least(greatest(p_limit, 1), 200)
    $$;

    create function platform.admin_workspaces(p_q text, p_state text, p_sort text, p_desc boolean, p_limit int, p_offset int)
    returns table (id uuid, slug text, name text, state text, created_at timestamptz, owner_email text, members bigint,
                   bytes bigint, total bigint)
    language sql stable {DEF} as $$
      with x as (
        select t.id, t.slug, t.name, t.state, t.created_at,
               (select m.email from platform.memberships m where m.tenant_id = t.id and m.user_sub = t.created_by) as owner_email,
               (select count(*) from platform.memberships m where m.tenant_id = t.id) as members,
               coalesce((select sum(v.bytes) from platform.dataset_versions v where v.tenant_id = t.id), 0)::bigint as bytes
          from platform.tenants t where t.state <> 'DELETED'
      )
      select x.*, count(*) over () from x
       where (p_q is null or x.slug ilike '%' || p_q || '%' escape '\\' or x.name ilike '%' || p_q || '%' escape '\\'
              or x.owner_email ilike '%' || p_q || '%' escape '\\')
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

    create function platform.admin_workspace(p_tid uuid)
    returns table (id uuid, slug text, name text, state text, created_at timestamptz, delete_after timestamptz,
                   owner_email text, members bigint, datasets bigint, connections bigint, pipelines bigint, bytes bigint,
                   jobs_30d bigint, failed_30d bigint, ai_messages bigint, ai_tokens bigint, credits bigint)
    language sql stable {DEF} as $$
      select t.id, t.slug, t.name, t.state, t.created_at, t.delete_after,
             (select m.email from platform.memberships m where m.tenant_id = t.id and m.user_sub = t.created_by),
             (select count(*) from platform.memberships m where m.tenant_id = t.id),
             (select count(*) from platform.datasets d where d.tenant_id = t.id),
             (select count(*) from platform.connections c where c.tenant_id = t.id),
             (select count(*) from platform.pipelines p where p.tenant_id = t.id),
             coalesce((select sum(v.bytes) from platform.dataset_versions v where v.tenant_id = t.id), 0)::bigint,
             (select count(*) from platform.jobs j where j.tenant_id = t.id and j.created_at > now() - interval '30 days'),
             (select count(*) from platform.jobs j where j.tenant_id = t.id and j.state in ('FAILED', 'TIMEOUT')
                and j.updated_at > now() - interval '30 days'),
             coalesce((select u.messages from platform.ai_usage u where u.tenant_id = t.id
                         and u.month = date_trunc('month', now() at time zone 'UTC')::date), 0)::bigint,
             coalesce((select u.input_tokens + u.output_tokens from platform.ai_usage u where u.tenant_id = t.id
                         and u.month = date_trunc('month', now() at time zone 'UTC')::date), 0)::bigint,
             coalesce((select b.balance from platform.credit_balances b where b.tenant_id = t.id), 0)::bigint
        from platform.tenants t where t.id = p_tid and t.state <> 'DELETED'
    $$;

    create function platform.admin_workspace_members(p_tid uuid)
    returns table (user_sub text, email text, role text, joined_at timestamptz)
    language sql stable {DEF} as $$
      select user_sub, email, role, created_at from platform.memberships where tenant_id = p_tid order by created_at
    $$;

    create function platform.admin_state_history(p_entity text, p_id uuid, p_limit int)
    returns table (from_state text, to_state text, reason_code text, reason_text text, actor_type text, actor_id text,
                   created_at timestamptz)
    language sql stable {DEF} as $$
      select from_state, to_state, reason_code, reason_text, actor_type, actor_id, created_at
        from platform.state_transitions where entity_type = p_entity and entity_id = p_id
       order by id desc limit least(greatest(p_limit, 1), 200)
    $$;

    -- one month: storage now, jobs created, AI use and the workspace's free-plan share (0032 counters)
    create function platform.admin_usage(p_month date, p_sort text, p_desc boolean, p_limit int, p_offset int)
    returns table (id uuid, slug text, state text, bytes bigint, jobs bigint, ai_messages bigint, ai_tokens bigint,
                   egress_bytes bigint, r2_class_a bigint, r2_class_b bigint, total bigint)
    language sql stable {DEF} as $$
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

    -- error_code only (worker.py puts the code there); never payloads, results or messages
    create function platform.admin_jobs_list(p_states text[], p_kind text, p_tenant uuid, p_limit int, p_offset int)
    returns table (id uuid, tenant_id uuid, slug text, kind text, state text, attempt int, max_attempts int,
                   error_code text, created_at timestamptz, updated_at timestamptz, total bigint)
    language sql stable {DEF} as $$
      select j.id, j.tenant_id, t.slug, j.kind, j.state, j.attempt, j.max_attempts, j.result ->> 'error_code',
             j.created_at, j.updated_at, count(*) over ()
        from platform.jobs j join platform.tenants t on t.id = j.tenant_id
       where (p_states is null or j.state = any(p_states)) and (p_kind is null or j.kind = p_kind)
         and (p_tenant is null or j.tenant_id = p_tenant)
       order by j.updated_at desc, j.id limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create function platform.admin_job(p_id uuid)
    returns table (id uuid, tenant_id uuid, slug text, kind text, state text, attempt int, max_attempts int,
                   error_code text, trace_id text, created_at timestamptz, updated_at timestamptz, next_attempt_at timestamptz)
    language sql stable {DEF} as $$
      select j.id, j.tenant_id, t.slug, j.kind, j.state, j.attempt, j.max_attempts, j.result ->> 'error_code',
             j.trace_id, j.created_at, j.updated_at, j.next_attempt_at
        from platform.jobs j join platform.tenants t on t.id = j.tenant_id where j.id = p_id
    $$;

    create function platform.admin_audit(p_tenant uuid, p_action text, p_actor text, p_since timestamptz,
                                         p_until timestamptz, p_limit int, p_offset int)
    returns table (id bigint, tenant_id uuid, slug text, seq bigint, occurred_at timestamptz, actor_sub text, action text,
                   target_type text, target_id text, detail jsonb, trace_id text, total bigint)
    language sql stable {DEF} as $$
      select e.id, e.tenant_id, t.slug, e.seq, e.occurred_at, e.actor_sub, e.action, e.target_type, e.target_id,
             e.detail, e.trace_id, count(*) over ()
        from audit.audit_events e join platform.tenants t on t.id = e.tenant_id
       where (p_tenant is null or e.tenant_id = p_tenant)
         and (p_action is null or e.action like p_action || '%')
         and (p_actor is null or e.actor_sub = p_actor)
         and (p_since is null or e.occurred_at >= p_since) and (p_until is null or e.occurred_at < p_until)
       order by e.occurred_at desc, e.id desc limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create function platform.admin_waitlist(p_limit int, p_offset int)
    returns table (email text, created_at timestamptz, total bigint)
    language sql stable {DEF} as $$
      select email, created_at, count(*) over () from platform.waitlist
       order by created_at desc limit least(greatest(p_limit, 1), 200) offset greatest(p_offset, 0)
    $$;

    create function platform.admin_signup_allow() returns table (entry text, added_at timestamptz)
    language sql stable {DEF} as $$
      select entry, added_at from platform.signup_allow order by added_at limit 500
    $$;

    create function platform.admin_migration_head() returns text
    language sql stable {DEF} as $$ select version_num from platform.alembic_version limit 1 $$;
    """ + "".join(f"\n    revoke all on function {f} from public;\n    grant execute on function {f} to udcp_app;"
                  for f in FUNCS))


def downgrade() -> None:
    op.execute("".join(f"drop function {f};\n" for f in FUNCS)
               + "drop table platform.admin_actions;\ndrop index audit.audit_events_actor;\n"
               + "".join(f"drop policy owner_admin_read on {t};\n" for t in READ))
