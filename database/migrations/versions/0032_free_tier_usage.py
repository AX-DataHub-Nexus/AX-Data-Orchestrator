"""Free-plan hard stops (ADR-0015 §8, user decision 2026-12-28; security review 2026-12-28 H1).

platform.free_usage is the source of truth for the monthly counters (R2 class A/B operations, egress bytes) per
person, workspace and the whole platform. Nobody gets the table: the app goes through SECURITY DEFINER functions,
owned by the NOLOGIN owner role, so it cannot rewrite a counter.

- free_charge: add n to the person, workspace and global rows in that order. strict: refuse (nothing added) and name
  the first scope that would pass its cap. not strict (bytes already sent): add anyway, name the first scope at its cap.
  A workspace's person is its creator (tenants.created_by) unless the caller names one, so more workspaces do not
  grow anyone's share.
- free_nic: the host NIC's tx_bytes counter, accumulated per month across reboots; the global egress row follows it
  so traffic the app cannot see (WAL, TLS, SSH, OS) counts too.
- stored_bytes_of: dataset bytes of everything a workspace's creator made, and of all workspaces plus the backup level.
"""
from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    create table platform.free_usage (
      month text not null,                       -- YYYYMM, or '-' for levels that are not monthly
      counter text not null,
      scope text not null check (scope in ('person', 'tenant', 'global')),
      subject text not null default '',
      used bigint not null default 0,
      updated_at timestamptz not null default now(),
      primary key (month, counter, scope, subject));
    alter table platform.free_usage enable row level security;
    alter table platform.free_usage force row level security;
    create policy owner_all on platform.free_usage for all to udcp_owner using (true) with check (true);
    create policy system_read on platform.free_usage for select to udcp_system using (true);
    grant select on platform.free_usage to udcp_system;
    create policy owner_storage_total on platform.dataset_versions for select to udcp_owner using (true);

    create function platform.free_charge(p_month text, p_counter text, p_n bigint, p_strict boolean, p_global_cap bigint,
                                         p_tenant uuid, p_tenant_cap bigint, p_sub text, p_sub_cap bigint)
    returns table (over text, person bigint, tenant bigint, total bigint)
    language plpgsql security definer set search_path = pg_catalog, platform, pg_temp as $$
    declare
      who text := p_sub;
      subjects text[];
      caps bigint[];
      scopes text[] := array['person', 'tenant', 'global'];
      used bigint[] := array[null, null, null]::bigint[];
      v bigint;
      hit text;
    begin
      if p_n < 0 then
        raise exception 'negative usage' using errcode = '22023';
      end if;
      if who is null and p_tenant is not null then
        select created_by into who from platform.tenants where id = p_tenant;
      end if;
      subjects := array[who, p_tenant::text, ''];
      caps := array[p_sub_cap, p_tenant_cap, p_global_cap];
      begin
        for i in 1..3 loop
          continue when subjects[i] is null;
          insert into platform.free_usage as u (month, counter, scope, subject, used)
          values (p_month, p_counter, scopes[i], subjects[i], p_n)
          on conflict (month, counter, scope, subject) do update set used = u.used + excluded.used, updated_at = now()
          returning u.used into v;
          used[i] := v;
          if hit is null and caps[i] is not null and (v > caps[i] or (not p_strict and v >= caps[i])) then
            hit := scopes[i];
            if p_strict then
              raise exception using errcode = 'UT010', message = hit;
            end if;
          end if;
        end loop;
      exception when sqlstate 'UT010' then  -- refused: the subtransaction undoes every row of this charge
        return query select hit, null::bigint, null::bigint, null::bigint;
        return;
      end;
      return query select hit, used[1], used[2], used[3];
    end $$;

    create function platform.free_used(p_month text, p_counter text) returns bigint
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select coalesce((select used from platform.free_usage
                        where month = p_month and counter = p_counter and scope = 'global' and subject = ''), 0)
    $$;

    create function platform.free_set_level(p_counter text, p_value bigint) returns void
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      insert into platform.free_usage (month, counter, scope, subject, used) values ('-', p_counter, 'global', '', p_value)
      on conflict (month, counter, scope, subject) do update set used = excluded.used, updated_at = now()
    $$;

    create function platform.free_nic(p_month text, p_raw bigint) returns bigint
    language plpgsql security definer set search_path = pg_catalog, platform, pg_temp as $$
    declare last bigint; delta bigint; total bigint;
    begin
      if p_raw is null or p_raw < 0 then
        raise exception 'invalid NIC counter' using errcode = '22023';
      end if;
      select used into last from platform.free_usage
       where month = '-' and counter = 'nic_tx_raw' and scope = 'global' and subject = '' for update;
      -- first reading: everything since boot counts (stricter); a smaller value means the host rebooted
      delta := case when last is null or p_raw < last then p_raw else p_raw - last end;
      perform platform.free_set_level('nic_tx_raw', p_raw);
      insert into platform.free_usage as u (month, counter, scope, subject, used) values (p_month, 'nic_tx', 'global', '', delta)
      on conflict (month, counter, scope, subject) do update set used = u.used + excluded.used, updated_at = now()
      returning u.used into total;
      insert into platform.free_usage as u (month, counter, scope, subject, used) values (p_month, 'egress_bytes', 'global', '', total)
      on conflict (month, counter, scope, subject) do update set used = greatest(u.used, excluded.used), updated_at = now();
      return total;
    end $$;

    create function platform.stored_bytes_of(p_tenant uuid) returns table (person bigint, total bigint)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select coalesce((select sum(v.bytes) from platform.dataset_versions v join platform.tenants t on t.id = v.tenant_id
                        where t.created_by = (select created_by from platform.tenants where id = p_tenant)), 0)::bigint,
             (coalesce((select sum(bytes) from platform.dataset_versions), 0)
              + coalesce((select used from platform.free_usage
                           where month = '-' and counter = 'r2_backup_bytes' and scope = 'global' and subject = ''), 0))::bigint
    $$;

    revoke all on function platform.free_charge(text, text, bigint, boolean, bigint, uuid, bigint, text, bigint) from public;
    revoke all on function platform.free_used(text, text) from public;
    revoke all on function platform.free_set_level(text, bigint) from public;
    revoke all on function platform.free_nic(text, bigint) from public;
    revoke all on function platform.stored_bytes_of(uuid) from public;
    grant execute on function platform.free_charge(text, text, bigint, boolean, bigint, uuid, bigint, text, bigint) to udcp_app, udcp_system;
    grant execute on function platform.free_used(text, text) to udcp_app, udcp_system;
    grant execute on function platform.free_nic(text, bigint) to udcp_app;
    grant execute on function platform.stored_bytes_of(uuid) to udcp_app, udcp_system;
    -- free_set_level (the backup level) is called by scripts/backup.py as the Postgres admin, never by the app
    """)


def downgrade() -> None:
    op.execute("""
    drop function platform.stored_bytes_of(uuid);
    drop function platform.free_nic(text, bigint);
    drop function platform.free_set_level(text, bigint);
    drop function platform.free_used(text, text);
    drop function platform.free_charge(text, text, bigint, boolean, bigint, uuid, bigint, text, bigint);
    drop policy owner_storage_total on platform.dataset_versions;
    drop table platform.free_usage;
    """)
