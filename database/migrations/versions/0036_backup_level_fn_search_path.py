"""Narrow backup-level setter and pg_temp last on every SECURITY DEFINER search_path (database review 2026-12-29 M2, LOW).

- platform.free_set_backup_level(bigint): sets only the 'r2_backup_bytes' level. udcp_backup gets EXECUTE on it
  (rls_fallback.py, re-applied by env.py) and loses free_set_level, which could overwrite any counter.
  Residual risk (ADR-0016 §5): udcp_backup still has free_charge, which can only add usage (a denial of service against
  the free-plan caps, never a bypass).
- SECURITY DEFINER functions in platform/audit whose search_path lacks pg_temp get it appended last, so a temporary
  object cannot shadow a name. Functions created later must write `pg_temp` themselves.
"""
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

FIX_SEARCH_PATH = """
do $$
declare f record;
begin
  for f in select p.oid::regprocedure as sig, cfg from pg_proc p join pg_namespace n on n.oid = p.pronamespace,
                  unnest(p.proconfig) cfg
           where p.prosecdef and n.nspname in ('platform', 'audit') and cfg like 'search_path=%'
             and cfg not like '%pg_temp%' loop
    execute format('alter function %s set search_path = %s, pg_temp', f.sig, substr(f.cfg, length('search_path=') + 1));
  end loop;
end $$;
"""


def upgrade() -> None:
    op.execute("""
    create function platform.free_set_backup_level(p_value bigint) returns void
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      select platform.free_set_level('r2_backup_bytes', p_value)
    $$;
    revoke all on function platform.free_set_backup_level(bigint) from public;
    do $$ begin
      if exists (select from pg_roles where rolname = 'udcp_backup') then
        revoke execute on function platform.free_set_level(text, bigint) from udcp_backup;
        grant execute on function platform.free_set_backup_level(bigint) to udcp_backup;
      end if;
    end $$;
    """)
    op.execute(FIX_SEARCH_PATH)


def downgrade() -> None:
    # the appended pg_temp stays: it is harmless and the old value is not recorded
    op.execute("drop function platform.free_set_backup_level(bigint)")
