import uuid
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from .config import DATABASE_URL

engine = create_engine(DATABASE_URL, pool_pre_ping=True)


@contextmanager
def tenant_session(tenant_id: uuid.UUID, user: str | None = None):
    """One transaction scoped to a tenant. RLS policies read app.tenant_id; unset => queries fail (fail-closed).
    `user` also scopes owner-only rows (conversations, 0021): without it they are invisible."""
    with Session(engine) as s, s.begin():
        s.execute(text("select set_config('app.tenant_id', :t, true), set_config('app.user_sub', :u, true)"),
                  {"t": str(tenant_id), "u": user or ""})
        yield s
