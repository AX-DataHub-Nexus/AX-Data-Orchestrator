"""Pre-launch account rules (feature-gap review 2026-12-29, M1/M3/M4).

- platform.consents: who accepted which terms/privacy version and the 14+ self-attestation, append-only. Per person,
  not per workspace: the app reaches it only through consent_add / consents_of (SECURITY DEFINER), so it can neither
  rewrite nor delete a record. It outlives account deletion as the proof of notice.
- platform.signup_allow: the invite-only allowlist (emails, or Google Workspace domains), managed by the operator CLI
  (udcp_system). The app only asks signup_listed(email, domain). UDCP_SIGNUP_ALLOW stays as a fallback.
- platform.waitlist: emails refused by the allowlist, joined through waitlist_join; kept 90 days (worker prune).
- platform.notify_prefs: per member and workspace, whether optional mail (job failures) is sent. Removed with the
  membership (FK cascade). Security, invitation and deletion mails ignore it.
"""
from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

TENANT = "(select platform.current_tenant())"


def upgrade() -> None:
    op.execute(f"""
    create table platform.consents (
      id bigint generated always as identity primary key,
      user_sub text not null check (length(user_sub) between 1 and 255),
      doc text not null check (doc in ('terms', 'privacy', 'age14')),
      version text not null check (length(version) between 1 and 40),
      accepted_at timestamptz not null default now()
    );
    create index consents_user on platform.consents (user_sub, doc, accepted_at desc);
    create index consents_age on platform.consents (accepted_at);

    create table platform.signup_allow (
      entry text primary key check (entry = lower(entry) and length(entry) between 3 and 320
                                    and entry ~ '^([^@[:space:]]+@)?[a-z0-9-]+(\\.[a-z0-9-]+)+$'),
      added_by text not null check (length(added_by) between 1 and 100),
      added_at timestamptz not null default now()
    );

    create table platform.waitlist (
      email text primary key check (email = lower(email) and length(email) between 3 and 320 and email like '%_@_%'),
      created_at timestamptz not null default now()
    );
    create index waitlist_age on platform.waitlist (created_at);

    do $$ declare t text; begin
      foreach t in array array['consents', 'signup_allow', 'waitlist'] loop
        execute format('alter table platform.%I enable row level security', t);
        execute format('alter table platform.%I force row level security', t);
        execute format('create policy owner_all on platform.%I for all to udcp_owner using (true) with check (true)', t);
      end loop;
    end $$;
    -- udcp_system (BYPASSRLS, operator CLI and worker): reads all three, curates the allowlist, prunes the waitlist
    grant select on platform.consents to udcp_system;
    grant select, insert, delete on platform.signup_allow to udcp_system;
    grant select, delete on platform.waitlist to udcp_system;

    create function platform.consent_add(p_sub text, p_doc text, p_version text) returns timestamptz
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      insert into platform.consents (user_sub, doc, version) values (p_sub, p_doc, p_version) returning accepted_at
    $$;
    create function platform.consents_of(p_sub text) returns table (doc text, version text, accepted_at timestamptz)
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select doc, version, accepted_at from platform.consents where user_sub = p_sub order by accepted_at, id
    $$;
    create function platform.signup_listed(p_email text, p_domain text) returns boolean
    language sql stable security definer set search_path = pg_catalog, platform, pg_temp as $$
      select exists (select 1 from platform.signup_allow where entry = lower(p_email) or entry = lower(p_domain))
    $$;
    create function platform.waitlist_join(p_email text) returns void
    language sql security definer set search_path = pg_catalog, platform, pg_temp as $$
      insert into platform.waitlist (email) values (lower(p_email)) on conflict (email) do nothing
    $$;
    revoke all on function platform.consent_add(text, text, text) from public;
    revoke all on function platform.consents_of(text) from public;
    revoke all on function platform.signup_listed(text, text) from public;
    revoke all on function platform.waitlist_join(text) from public;
    grant execute on function platform.consent_add(text, text, text) to udcp_app;
    grant execute on function platform.consents_of(text) to udcp_app, udcp_system;
    grant execute on function platform.signup_listed(text, text) to udcp_app;
    grant execute on function platform.waitlist_join(text) to udcp_app;

    create table platform.notify_prefs (
      tenant_id uuid not null references platform.tenants(id),
      user_sub text not null,
      job_failures boolean not null default true,
      updated_at timestamptz not null default now(),
      primary key (tenant_id, user_sub),
      foreign key (tenant_id, user_sub) references platform.memberships (tenant_id, user_sub) on delete cascade
    );
    alter table platform.notify_prefs enable row level security;
    alter table platform.notify_prefs force row level security;
    create policy tenant_isolation on platform.notify_prefs using (tenant_id = {TENANT}) with check (tenant_id = {TENANT});
    grant select, insert on platform.notify_prefs to udcp_app;
    grant update (job_failures, updated_at) on platform.notify_prefs to udcp_app;
    grant select on platform.notify_prefs to udcp_system;
    """)


def downgrade() -> None:
    op.execute("""
    drop table platform.notify_prefs;
    drop function platform.waitlist_join(text);
    drop function platform.signup_listed(text, text);
    drop function platform.consents_of(text);
    drop function platform.consent_add(text, text, text);
    drop table platform.waitlist;
    drop table platform.signup_allow;
    drop table platform.consents;
    """)
