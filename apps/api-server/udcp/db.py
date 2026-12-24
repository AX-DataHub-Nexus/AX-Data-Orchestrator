import uuid
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from .config import DATABASE_URL

# Explicit budget against max_connections=100 (review §5): up to 20 per API process, the worker's system engine keeps
# SQLAlchemy's default 5+10, Keycloak and migrations take the rest. A request waits at most 10 s for a connection.
engine = create_engine(DATABASE_URL, pool_pre_ping=True, pool_size=10, max_overflow=10, pool_timeout=10)


@contextmanager
def tenant_session(tenant_id: uuid.UUID, user: str | None = None):
    """One transaction scoped to a tenant. RLS policies read app.tenant_id; unset => queries fail (fail-closed).
    `user` also scopes owner-only rows (conversations, 0021): without it they are invisible."""
    with Session(engine) as s, s.begin():
        s.execute(text("select set_config('app.tenant_id', :t, true), set_config('app.user_sub', :u, true)"),
                  {"t": str(tenant_id), "u": user or ""})
        yield s
