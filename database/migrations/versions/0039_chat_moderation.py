"""Agent chat moderation and account blacklist (ADR-0018).

- platform.conversations gets a state machine (OPEN -> CLOSED, docs/architecture/04 §2.8) guarded by
  platform.guard_state like jobs and tenants, plus profanity_count: the second profanity hit closes the conversation.
- platform.account_blocks: accounts blocked for security abuse through the agent, by user id and verified email, so
  signing in again with the same Google account stays blocked. Per person, not per workspace, like consents (0034):
  the app reaches it only through the SECURITY DEFINER functions below. Lifting keeps the row (lifted_at/lifted_by)
  as the record. No offending text is stored anywhere: only the signal name.
"""
from alembic import op

revision = "0039"
down_revision = "0038"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    alter table platform.conversations
      add column state text not null default 'OPEN' check (state in ('OPEN', 'CLOSED')),
      add column row_version int not null default 1,
      add column profanity_count int not null default 0 check (profanity_count >= 0);
    grant update (state, row_version, profanity_count) on platform.conversations to udcp_app;
    create trigger conversations_guard_state before update of state on platform.conversations
      for each row execute function platform.guard_state();

    create table platform.account_blocks (
      id bigint generated always as identity primary key,
      user_sub text not null check (length(user_sub) between 1 and 255),
      email text check (email = lower(email) and length(email) between 3 and 320),
      reason text not null check (reason ~ '^[a-z_.]{3,60}$'),
      tenant_id uuid,  -- the workspace it happened in; no FK, the record outlives the workspace
      created_at timestamptz not null default now(),
      lifted_at timestamptz,
      lifted_by text check (length(lifted_by) between 1 and 320),
      check ((lifted_at is null) = (lifted_by is null))
    );
    create unique index account_blocks_live_sub on platform.account_blocks (user_sub) where lifted_at is null;
    create index account_blocks_live_email on platform.account_blocks (email) where lifted_at is null;
    alter table platform.account_blocks enable row level security;
    alter table platform.account_blocks force row level security;
    create policy owner_all on platform.account_blocks for all to udcp_owner using (true) with check (true);
    grant select on platform.account_blocks to udcp_system;

    create function platform.account_block(p_sub text, p_email text, p_reason text, p_tenant uuid) returns boolean
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      with i as (insert into platform.account_blocks (user_sub, email, reason, tenant_id)
                 values (p_sub, lower(p_email), p_reason, p_tenant)
                 on conflict (user_sub) where lifted_at is null do nothing returning 1)
      select exists (select 1 from i)
    $$;
    create function platform.account_blocked(p_sub text, p_email text) returns boolean
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select exists (select 1 from platform.account_blocks where lifted_at is null
                     and (user_sub = p_sub or (p_email is not null and email = lower(p_email))))
    $$;
    create function platform.account_blocks_list()
    returns table (id bigint, user_sub text, email text, reason text, tenant_id uuid, created_at timestamptz,
                   lifted_at timestamptz, lifted_by text)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select id, user_sub, email, reason, tenant_id, created_at, lifted_at, lifted_by
      from platform.account_blocks order by (lifted_at is null) desc, id desc limit 200
    $$;
    create function platform.account_unblock(p_id bigint, p_by text) returns text
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      update platform.account_blocks set lifted_at = now(), lifted_by = p_by
      where id = p_id and lifted_at is null returning user_sub
    $$;
    revoke all on function platform.account_block(text, text, text, uuid) from public;
    revoke all on function platform.account_blocked(text, text) from public;
    revoke all on function platform.account_blocks_list() from public;
    revoke all on function platform.account_unblock(bigint, text) from public;
    grant execute on function platform.account_block(text, text, text, uuid) to udcp_app;
    grant execute on function platform.account_blocked(text, text) to udcp_app, udcp_system;
    grant execute on function platform.account_blocks_list() to udcp_app, udcp_system;
    grant execute on function platform.account_unblock(bigint, text) to udcp_app, udcp_system;
    """)


def downgrade() -> None:
    op.execute("""
    drop function platform.account_unblock(bigint, text);
    drop function platform.account_blocks_list();
    drop function platform.account_blocked(text, text);
    drop function platform.account_block(text, text, text, uuid);
    drop table platform.account_blocks;
    drop trigger conversations_guard_state on platform.conversations;
    revoke update (state, row_version, profanity_count) on platform.conversations from udcp_app;
    alter table platform.conversations drop column profanity_count, drop column row_version, drop column state;
    """)
