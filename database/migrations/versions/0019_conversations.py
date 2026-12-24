"""Agent conversations are kept (P1): a refresh or another device no longer loses them.

- conversations: one per chat, owned by one member (user_sub). Only that member sees it; the API filters by owner
  on top of the tenant RLS policy.
- conversation_messages: the turns as the member saw them (text and the proposal cards), not the tool traffic.
  Answers can quote rows from connected data, so both tables live and die with the workspace (worker purge) and
  with the membership (a member who leaves takes their conversations along).
"""
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"


def rls(table: str) -> str:
    return f"""
    alter table platform.{table} enable row level security;
    alter table platform.{table} force row level security;
    create policy tenant_isolation on platform.{table} using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    """


def upgrade() -> None:
    op.execute(f"""
    create table platform.conversations (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      user_sub text not null,
      title text not null check (length(title) between 1 and 80),
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      unique (id, tenant_id)
    );
    {rls("conversations")}
    create index conversations_owner on platform.conversations (tenant_id, user_sub, updated_at desc);
    grant select, insert, delete on platform.conversations to udcp_app;
    grant update (title, updated_at) on platform.conversations to udcp_app;
    grant select, delete on platform.conversations to udcp_system;

    create table platform.conversation_messages (
      id bigint generated always as identity primary key,
      tenant_id uuid not null,
      conversation_id uuid not null,
      role text not null check (role in ('user', 'assistant')),
      text text not null check (length(text) <= 40000),
      proposals jsonb not null default '[]',
      created_at timestamptz not null default now(),
      foreign key (conversation_id, tenant_id) references platform.conversations (id, tenant_id) on delete cascade
    );
    {rls("conversation_messages")}
    create index conversation_messages_conv on platform.conversation_messages (conversation_id, id);
    grant select, insert on platform.conversation_messages to udcp_app;
    grant select, delete on platform.conversation_messages to udcp_system;
    """)


def downgrade() -> None:
    op.execute("drop table platform.conversation_messages; drop table platform.conversations;")
