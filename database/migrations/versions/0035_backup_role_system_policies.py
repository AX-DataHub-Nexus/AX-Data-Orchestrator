"""Backup role grants and the Neon BYPASSRLS fallback (ADR-0016 §5). Harmless where it is not needed.

The SQL lives in ../rls_fallback.py (read its docstring): env.py runs it again after every later upgrade, so RLS tables
added later and a udcp_backup created later get the same grants and policies. Idempotent.
Review: database-reviewer (ADR-0016 §10 F; 2026-12-29 H2).
"""
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

from rls_fallback import SQL  # noqa: E402  (env.py puts the migrations folder on sys.path)

FUNCS = ("platform.free_charge(text, text, bigint, boolean, bigint, uuid, bigint, text, bigint)",
         "platform.free_used(text, text)", "platform.free_set_level(text, bigint)", "platform.stored_bytes_of(uuid)")


def upgrade() -> None:
    op.execute(SQL)


def downgrade() -> None:
    revokes = "\n".join(f"execute 'revoke execute on function {f} from udcp_backup';" for f in FUNCS)
    op.execute(f"""
    do $$
    declare t record;
    begin
      for t in select schemaname, tablename, policyname from pg_policies
               where policyname in ('system_all', 'backup_read') and schemaname in ('platform', 'audit') loop
        execute format('drop policy %I on %I.%I', t.policyname, t.schemaname, t.tablename);
      end loop;
      if exists (select from pg_roles where rolname = 'udcp_backup') then
        {revokes}
      end if;
    end $$;
    """)
