"""Backup-role grants and the Neon BYPASSRLS fallback policies (ADR-0016 §5), shared by migration 0035 and env.py.

Idempotent: run by 0035 and again by env.py after every upgrade at or past 0035, so RLS tables added by later
migrations and a udcp_backup created later (roles.psql) are covered too. Runs as udcp_owner (the table owner).
- udcp_backup (always created by roles.psql, LOGIN only with PG_BACKUP_PASSWORD): EXECUTE on the functions
  scripts/backup.py calls, each only if it exists yet. Its read access is pg_read_all_data (roles.psql).
- Where udcp_system / udcp_backup lacks BYPASSRLS (Neon may refuse it to a non-superuser), every RLS table in
  platform and audit gets a permissive policy for that role only: system_all (all rows, as BYPASSRLS gave it) and
  backup_read (SELECT). Table privileges still decide what each role may do. With BYPASSRLS nothing is created.
- Missing policies are created; existing ones are left alone (no ACCESS EXCLUSIVE lock on every table each deploy).
"""
BACKUP_FUNCS = ("platform.free_charge(text, text, bigint, boolean, bigint, uuid, bigint, text, bigint)",
                "platform.free_used(text, text)", "platform.stored_bytes_of(uuid)", "platform.free_set_backup_level(bigint)",
                "platform.ops_mark(text)")

SQL = """
do $$
declare t record; f text;
begin
  if exists (select from pg_roles where rolname = 'udcp_backup') then
    foreach f in array array[%s] loop
      if to_regprocedure(f) is not null then
        execute format('grant execute on function %%s to udcp_backup', f);
      end if;
    end loop;
  end if;
  for t in select n.nspname, c.relname, c.oid from pg_class c join pg_namespace n on n.oid = c.relnamespace
           where c.relrowsecurity and c.relkind in ('r', 'p') and n.nspname in ('platform', 'audit') loop
    if exists (select from pg_roles where rolname = 'udcp_system' and not rolbypassrls)
       and not exists (select from pg_policy where polrelid = t.oid and polname = 'system_all') then
      execute format('create policy system_all on %%I.%%I to udcp_system using (true) with check (true)',
                     t.nspname, t.relname);
    end if;
    if exists (select from pg_roles where rolname = 'udcp_backup' and not rolbypassrls)
       and not exists (select from pg_policy where polrelid = t.oid and polname = 'backup_read') then
      execute format('create policy backup_read on %%I.%%I for select to udcp_backup using (true)', t.nspname, t.relname);
    end if;
  end loop;
end $$;
""" % ", ".join(f"'{f}'" for f in BACKUP_FUNCS)
