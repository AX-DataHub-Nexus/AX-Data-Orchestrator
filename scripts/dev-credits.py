"""Development only: top every ACTIVE workspace up to TARGET credits (a 'grant' ledger row for the difference).

Not done at workspace creation, so tests keep starting from 0. Refuses to run unless APP_ENV=development.
"""
import sys

from sqlalchemy import text

from udcp.config import APP_ENV
from udcp.db import tenant_session
from udcp.provisioning import system_engine

TARGET = 10_000

if APP_ENV != "development":
    sys.exit("dev-credits: APP_ENV must be development")

with system_engine().connect() as c:  # read-only listing across tenants; writes go through tenant_session (RLS)
    tenants = c.execute(text("select id, slug from platform.tenants where state = 'ACTIVE' and slug not like 'zz_test_%'")).all()

for tid, slug in tenants:
    with tenant_session(tid) as s:
        bal = s.execute(text("select balance from platform.credit_balances for update")).scalar_one_or_none() or 0
        add = TARGET - bal
        if add > 0:
            s.execute(text("""insert into platform.credit_balances (tenant_id, balance) values (:t, :c)
                on conflict (tenant_id) do update set balance = platform.credit_balances.balance + :c, updated_at = now()"""),
                      {"t": tid, "c": add})
            s.execute(text("insert into platform.credit_ledger (tenant_id, delta, reason, ref, actor) "
                           "values (:t, :d, 'grant', 'dev-credits', 'system:dev-credits')"), {"t": tid, "d": add})
    print(f"dev-credits: {slug}: {bal} -> {max(bal, TARGET)}")
