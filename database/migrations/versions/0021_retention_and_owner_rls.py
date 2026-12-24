"""Retention and owner-only rows (P1 leftovers).

- Audit retention: events older than 2 years are pruned by the worker (PIPA access-log minimum is 1-2 years; past
  that, member ids and emails in old events are not kept). The chain stays verifiable: the last pruned event's seq
  and hash become the tenant's anchor, and both chain() and first_broken_seq() start from it.
- Data-layer schemas (ADR-0007, t_<slug>_{stg,std,dom,mart}) are dropped with the workspace: drop_tenant_schemas
  runs as the owner and drops only those four names.
- Conversations are owner-only in the database too, not only in the API: a restrictive policy for udcp_app on
  app.user_sub (set by tenant_session(user=...)). The worker (udcp_system, BYPASSRLS) still sweeps them.
"""
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"
OLD_CHAIN = """
    create or replace function audit.chain() returns trigger language plpgsql as $$
    declare last audit.audit_events;
    begin
      perform pg_advisory_xact_lock(hashtextextended('audit:' || new.tenant_id::text, 0));
      select * into last from audit.audit_events where tenant_id = new.tenant_id order by seq desc limit 1;
      new.seq := coalesce(last.seq, 0) + 1;
      new.prev_hash := last.hash;
      new.hash := audit.event_hash(new);
      return new;
    end $$;
    create or replace function audit.first_broken_seq() returns bigint language sql stable as $$
      select min(seq) from (
        select seq, hash, prev_hash, audit.event_hash(e) as recomputed,
               lag(hash) over (order by seq) as expected_prev,
               lag(seq) over (order by seq) as prev_seq
          from audit.audit_events e
      ) c
      where hash <> recomputed or prev_hash is distinct from expected_prev
         or seq <> coalesce(prev_seq, 0) + 1
    $$;"""


def upgrade() -> None:
    op.execute(f"""
    create table audit.chain_anchors (
      tenant_id uuid primary key,
      seq bigint not null,
      hash bytea not null,
      pruned_at timestamptz not null default now()
    );
    alter table audit.chain_anchors enable row level security;
    alter table audit.chain_anchors force row level security;
    create policy tenant_isolation on audit.chain_anchors using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    grant select on audit.chain_anchors to udcp_app;
    grant select, insert, update on audit.chain_anchors to udcp_system;
    grant delete on audit.audit_events to udcp_system;

    create or replace function audit.chain() returns trigger language plpgsql as $$
    declare last audit.audit_events; anchor audit.chain_anchors;
    begin
      perform pg_advisory_xact_lock(hashtextextended('audit:' || new.tenant_id::text, 0));
      select * into last from audit.audit_events where tenant_id = new.tenant_id order by seq desc limit 1;
      if last.seq is null then  -- nothing left after pruning: continue from the anchor
        select * into anchor from audit.chain_anchors where tenant_id = new.tenant_id;
        new.seq := coalesce(anchor.seq, 0) + 1;
        new.prev_hash := anchor.hash;
      else
        new.seq := last.seq + 1;
        new.prev_hash := last.hash;
      end if;
      new.hash := audit.event_hash(new);
      return new;
    end $$;

    create or replace function audit.first_broken_seq() returns bigint language sql stable as $$
      select min(seq) from (
        select seq, hash, prev_hash, audit.event_hash(e) as recomputed,
               coalesce(lag(hash) over (order by seq),
                        (select a.hash from audit.chain_anchors a where a.tenant_id = e.tenant_id)) as expected_prev,
               coalesce(lag(seq) over (order by seq),
                        (select a.seq from audit.chain_anchors a where a.tenant_id = e.tenant_id), 0) as prev_seq
          from audit.audit_events e
      ) c
      where hash <> recomputed or prev_hash is distinct from expected_prev or seq <> prev_seq + 1
    $$;

    create function platform.drop_tenant_schemas(p_slug text) returns int
    language plpgsql security definer set search_path = pg_catalog as $$
    declare n int := 0; layer text; name text;
    begin
      if p_slug !~ '^[a-z][a-z0-9_]{{1,40}}$' then
        raise exception 'invalid slug' using errcode = '22023';
      end if;
      foreach layer in array array['stg', 'std', 'dom', 'mart'] loop
        name := format('t_%s_%s', p_slug, layer);
        if exists (select 1 from pg_namespace where nspname = name) then
          execute format('drop schema %I cascade', name);
          n := n + 1;
        end if;
      end loop;
      return n;
    end $$;
    revoke all on function platform.drop_tenant_schemas(text) from public;
    grant execute on function platform.drop_tenant_schemas(text) to udcp_system;

    create policy owner_only on platform.conversations as restrictive for all to udcp_app
      using (user_sub = current_setting('app.user_sub', true))
      with check (user_sub = current_setting('app.user_sub', true));
    create policy owner_only on platform.conversation_messages as restrictive for all to udcp_app
      using (exists (select 1 from platform.conversations c where c.id = conversation_id))
      with check (exists (select 1 from platform.conversations c where c.id = conversation_id));
    """)


def downgrade() -> None:
    op.execute(f"""
    drop policy owner_only on platform.conversation_messages;
    drop policy owner_only on platform.conversations;
    drop function platform.drop_tenant_schemas(text);
    {OLD_CHAIN}
    revoke delete on audit.audit_events from udcp_system;
    drop table audit.chain_anchors;
    """)
