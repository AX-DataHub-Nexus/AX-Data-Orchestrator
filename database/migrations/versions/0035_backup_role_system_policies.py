"""Backup role grants and the Neon BYPASSRLS fallback (ADR-0016 §5). Harmless where it is not needed.

- udcp_backup (made by roles.psql only when PG_BACKUP_PASSWORD is set): EXECUTE on the free-plan functions that
  scripts/backup.py uses (free_charge, free_used, free_set_level, stored_bytes_of). Its read access is pg_read_all_data.
- Fallback: where udcp_system or udcp_backup has no BYPASSRLS (Neon may refuse it to a non-superuser), every RLS table
  in platform and audit gets a permissive policy for that role only: udcp_system all rows (as BYPASSRLS gave it),
  udcp_backup SELECT only. Table privileges still decide what each role may do. Where the role has BYPASSRLS
  (local dev, CI), nothing is created.
- shortcut: covers RLS tables that exist now. A later migration adding an RLS table on such a database must add the
  same two policies (or run this block again); until then udcp_system sees no rows there.
Review: database-reviewer (ADR-0016 §10 F).
"""
from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None

FUNCS = ("platform.free_charge(text, text, bigint, boolean, bigint, uuid, bigint, text, bigint)",
         "platform.free_used(text, text)", "platform.free_set_level(text, bigint)", "platform.stored_bytes_of(uuid)")


def upgrade() -> None:
    grants = "\n".join(f"execute 'grant execute on function {f} to udcp_backup';" for f in FUNCS)
    op.execute(f"""
    do $$
    declare t record;
    begin
      if exists (select from pg_roles where rolname = 'udcp_backup') then
        {grants}
      end if;
      for t in select n.nspname, c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
               where c.relrowsecurity and c.relkind in ('r', 'p') and n.nspname in ('platform', 'audit') loop
        if exists (select from pg_roles where rolname = 'udcp_system' and not rolbypassrls) then
          execute format('create policy system_all on %I.%I to udcp_system using (true) with check (true)',
                         t.nspname, t.relname);
        end if;
        if exists (select from pg_roles where rolname = 'udcp_backup' and not rolbypassrls) then
          execute format('create policy backup_read on %I.%I for select to udcp_backup using (true)', t.nspname, t.relname);
        end if;
      end loop;
    end $$;
    """)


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
