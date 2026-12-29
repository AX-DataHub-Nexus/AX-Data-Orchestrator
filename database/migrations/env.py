"""Alembic env: raw-SQL migrations as udcp_migrator, creating objects as udcp_owner (never as the app role).
After every run at or past 0035 the backup grants and BYPASSRLS fallback policies are re-applied (rls_fallback.py),
so later RLS tables and a late udcp_backup are covered."""
import sys
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, text

sys.path.insert(0, str(Path(__file__).parent))  # rls_fallback, shared with migration 0035
from rls_fallback import SQL as RLS_FALLBACK  # noqa: E402

from udcp.config import db_url  # noqa: E402

with create_engine(db_url("migrator")).connect() as conn:
    conn.execute(text("set role udcp_owner"))  # objects end up owned by the NOLOGIN owner role
    conn.commit()
    context.configure(connection=conn, version_table_schema="platform", transaction_per_migration=True)
    with context.begin_transaction():
        context.run_migrations()
    if not context.is_offline_mode():
        rev = conn.execute(text("select max(version_num) from platform.alembic_version")).scalar() \
            if conn.execute(text("select to_regclass('platform.alembic_version')")).scalar() else None
        if rev and rev >= "0035":  # revisions are zero-padded 4-digit strings
            conn.execute(text(RLS_FALLBACK))
        conn.commit()
