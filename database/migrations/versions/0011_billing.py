"""Subscriptions, payments and AI usage metering (stage 8 billing, docs/architecture/12 §billing).

- subscriptions: one per workspace. state follows the "subscription" machine (packages/state-machine) and is guarded
  by platform.guard_state like connections and jobs. The provider billing key is envelope-encrypted with the vault
  (same columns as secret_versions); only its card hint is shown.
- payments: insert-only record of every charge attempt, DONE or FAILED. provider 'mock' marks development charges
  that never reached a payment company.
- ai_usage: per workspace per month counters. The API increments them atomically before each assistant call.
- tenants.plan stays system-only: the worker reconciles it from the subscription state.
"""
from alembic import op

revision = "0011"
down_revision = "0010"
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
    create table platform.subscriptions (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null unique references platform.tenants(id),
      plan text not null check (plan in ('pro')),
      state text not null default 'PENDING' check (state in ('PENDING', 'ACTIVE', 'PAST_DUE', 'CANCELED')),
      provider text not null check (provider in ('toss', 'mock')),
      customer_key uuid not null default gen_random_uuid(),
      key_version int not null default 0,
      kek_id text,
      wrapped_dek bytea,
      ciphertext bytea,
      card_hint text check (card_hint is null or length(card_hint) <= 40),
      current_period_end timestamptz,
      next_charge_at timestamptz,
      cancel_at_period_end boolean not null default false,
      failed_attempts int not null default 0 check (failed_attempts >= 0),
      row_version int not null default 1,
      created_by text not null,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now(),
      unique (id, tenant_id)
    );
    {rls("subscriptions")}
    create index subscriptions_due on platform.subscriptions (next_charge_at) where state in ('ACTIVE', 'PAST_DUE');
    create trigger subscriptions_guard_state before update of state on platform.subscriptions
      for each row execute function platform.guard_state();
    grant select, insert on platform.subscriptions to udcp_app;
    grant update (plan, state, provider, customer_key, key_version, kek_id, wrapped_dek, ciphertext, card_hint,
                  current_period_end, next_charge_at, cancel_at_period_end, failed_attempts, row_version, updated_at)
      on platform.subscriptions to udcp_app;
    grant select, update on platform.subscriptions to udcp_system;

    create table platform.payments (
      id uuid primary key default gen_random_uuid(),
      tenant_id uuid not null references platform.tenants(id),
      subscription_id uuid not null,
      order_id text not null unique check (length(order_id) between 6 and 64),
      amount int not null check (amount >= 0),
      status text not null check (status in ('DONE', 'FAILED')),
      provider text not null check (provider in ('toss', 'mock')),
      payment_key text check (payment_key is null or length(payment_key) <= 200),
      failure_code text check (failure_code is null or length(failure_code) <= 100),
      period_end timestamptz,
      created_at timestamptz not null default now(),
      foreign key (subscription_id, tenant_id) references platform.subscriptions (id, tenant_id)
    );
    {rls("payments")}
    create index payments_tenant on platform.payments (tenant_id, created_at desc);
    grant select, insert on platform.payments to udcp_app, udcp_system;

    create table platform.ai_usage (
      tenant_id uuid not null references platform.tenants(id),
      month date not null check (extract(day from month) = 1),
      messages int not null default 0 check (messages >= 0),
      input_tokens bigint not null default 0 check (input_tokens >= 0),
      output_tokens bigint not null default 0 check (output_tokens >= 0),
      updated_at timestamptz not null default now(),
      primary key (tenant_id, month)
    );
    {rls("ai_usage")}
    grant select, insert on platform.ai_usage to udcp_app;
    grant update (messages, input_tokens, output_tokens, updated_at) on platform.ai_usage to udcp_app;
    grant select on platform.ai_usage to udcp_system;
    """)


def downgrade() -> None:
    op.execute("""
    drop table platform.ai_usage;
    drop table platform.payments;
    drop table platform.subscriptions;
    """)
