"""Operator controls (launch audit P0-9, P0-4).

- memberships_of also lists SUSPENDED workspaces (with state), so the API answers TENANT.SUSPENDED instead of
  "not a member". ACTIVE <-> SUSPENDED moves only through the state machine (packages/state-machine, tenant).
- topups.refunded_amount/refunded_at: set once by `python -m udcp.admin refund` after Toss confirmed the cancel,
  so a second run does nothing.
"""
from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

MEMBERSHIPS_OF = """
    drop function platform.memberships_of(text);
    create function platform.memberships_of(p_sub text)
    returns table (tenant_id uuid, slug text, name text, role text, state text, delete_after timestamptz)
    language sql stable security definer set search_path = pg_catalog, platform as $$
      select m.tenant_id, t.slug, t.name, m.role, t.state, t.delete_after
        from platform.memberships m join platform.tenants t on t.id = m.tenant_id
       where m.user_sub = p_sub and t.state in ({states})
       order by m.created_at
    $$;
    revoke all on function platform.memberships_of(text) from public;
    grant execute on function platform.memberships_of(text) to udcp_app;"""


def upgrade() -> None:
    op.execute(MEMBERSHIPS_OF.format(states="'ACTIVE', 'SUSPENDED', 'DELETION_SCHEDULED'") + """
    alter table platform.topups
      add column refunded_amount int not null default 0 check (refunded_amount >= 0 and refunded_amount <= amount),
      add column refunded_at timestamptz;
    grant update (refunded_amount, refunded_at) on platform.topups to udcp_app;
    """)


def downgrade() -> None:
    op.execute(MEMBERSHIPS_OF.format(states="'ACTIVE', 'DELETION_SCHEDULED'") + """
    revoke update (refunded_amount, refunded_at) on platform.topups from udcp_app;
    alter table platform.topups drop column refunded_at, drop column refunded_amount;
    """)
