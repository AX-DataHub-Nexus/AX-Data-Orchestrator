"""Credits replace subscriptions (ADR-0014): a workspace tops up a balance and AI calls on the operator's keys spend it.

- credit_balances: one row per workspace, never negative. Spending is one guarded UPDATE (balance >= cost), so two
  concurrent calls cannot overdraw it.
- credit_ledger: insert-only record of every change (top-up +, AI call -, grant/refund). The balance is its running
  sum; the ledger is the evidence.
- topups: one row per payment attempt. PENDING when the console opens the payment window; the API confirms the
  amount with the payment company before it turns DONE and adds credits.
- Gone: subscriptions (their billing keys go with the table) and tenants.plan. payments stays as the record of past
  subscription charges (kept by law); its link to subscriptions is dropped.
"""
from alembic import op

revision = "0018"
down_revision = "0017"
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
    alter table platform.payments drop constraint if exists payments_subscription_id_tenant_id_fkey;
    alter table platform.payments alter column subscription_id drop not null;
    drop table platform.subscriptions;
    alter table platform.tenants drop column plan;

    create table platform.credit_balances (
      tenant_id uuid primary key references platform.tenants(id),
      balance bigint not null default 0 check (balance >= 0),
      updated_at timestamptz not null default now()
    );
    {rls("credit_balances")}
    grant select, insert on platform.credit_balances to udcp_app;
    grant update (balance, updated_at) on platform.credit_balances to udcp_app;
    grant select on platform.credit_balances to udcp_system;

    create table platform.credit_ledger (
      id bigint generated always as identity primary key,
      tenant_id uuid not null references platform.tenants(id),
      delta bigint not null check (delta <> 0),
      reason text not null check (reason in ('topup', 'ai_message', 'grant', 'refund')),
      ref text check (ref is null or length(ref) <= 120),
      actor text,
      created_at timestamptz not null default now()
    );
    {rls("credit_ledger")}
    create index credit_ledger_tenant on platform.credit_ledger (tenant_id, created_at desc);
    grant select, insert on platform.credit_ledger to udcp_app;
    grant select on platform.credit_ledger to udcp_system;

    create table platform.topups (
      order_id text primary key check (length(order_id) between 6 and 64),
      tenant_id uuid not null references platform.tenants(id),
      amount int not null check (amount > 0),
      credits int not null check (credits > 0),
      state text not null default 'PENDING' check (state in ('PENDING', 'DONE', 'FAILED')),
      provider text not null check (provider in ('toss', 'mock')),
      payment_key text check (payment_key is null or length(payment_key) <= 200),
      failure_code text check (failure_code is null or length(failure_code) <= 100),
      receipt_url text check (receipt_url is null or length(receipt_url) <= 500),
      created_by text not null,
      created_at timestamptz not null default now(),
      updated_at timestamptz not null default now()
    );
    {rls("topups")}
    create index topups_tenant on platform.topups (tenant_id, created_at desc);
    grant select, insert on platform.topups to udcp_app;
    grant update (state, payment_key, failure_code, receipt_url, updated_at) on platform.topups to udcp_app;
    grant select on platform.topups to udcp_system;
    """)


def downgrade() -> None:
    raise RuntimeError("0018 drops subscriptions and tenants.plan; restore from backup instead of downgrading")
