import os
import uuid
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from .config import DATABASE_URL

# Behind the Neon transaction pooler (ADR-0016 §5) the pooler reuses connections and an idle one may keep the compute
# awake, so the process holds none. Safe because every session setting here is set_config(..., true), transaction-scoped.
NULLPOOL = os.environ.get("UDCP_DB_NULLPOOL") == "1"
# Else an explicit budget against max_connections=100 (review §5): up to 20 per API process, the worker's system engine
# keeps SQLAlchemy's default 5+10, migrations and tools take the rest. A request waits at most 10 s for a connection.
CONNECT = {"connect_timeout": 10}  # a suspended Neon compute wakes in a few hundred ms; a dead host fails fast
engine = (create_engine(DATABASE_URL, poolclass=NullPool, connect_args=CONNECT) if NULLPOOL else
          create_engine(DATABASE_URL, pool_pre_ping=True, pool_size=10, max_overflow=10, pool_timeout=10, connect_args=CONNECT))


@contextmanager
def tenant_session(tenant_id: uuid.UUID, user: str | None = None):
    """One transaction scoped to a tenant. RLS policies read app.tenant_id; unset => queries fail (fail-closed).
    `user` also scopes owner-only rows (conversations, 0021): without it they are invisible."""
    with Session(engine) as s, s.begin():
        s.execute(text("select set_config('app.tenant_id', :t, true), set_config('app.user_sub', :u, true)"),
                  {"t": str(tenant_id), "u": user or ""})
        yield s
