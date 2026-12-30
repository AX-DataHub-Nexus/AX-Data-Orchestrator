-- Remove workspaces created by the test suite (slug prefix zz_test_) and their rows. DEVELOPMENT DB ONLY:
-- runs as the postgres superuser inside the local container (make test-clean checks APP_ENV=development).
-- Triggers are skipped (session_replication_role=replica) because keep_an_owner forbids removing the last owner.
-- The legacy pattern matches residue from before the prefix existed (t_/w_ + 12 hex).
\set ON_ERROR_STOP on
begin;
set local session_replication_role = replica;
create temp table gone on commit drop as
  select id from platform.tenants where slug like 'zz\_test\_%' or slug ~ '^(t|w)_[0-9a-f]{12}$'
  -- purged test workspaces lose their slug (zdel_...): find them by the slug they were created with
  or (state = 'DELETED' and exists (select 1 from audit.audit_events a where a.tenant_id = platform.tenants.id
        and a.action = 'tenant.created' and a.detail->>'slug' like 'zz\_test\_%'));
delete from platform.ai_usage       where tenant_id in (select id from gone);
delete from platform.payments       where tenant_id in (select id from gone);
delete from platform.topups         where tenant_id in (select id from gone);
delete from platform.credit_ledger  where tenant_id in (select id from gone);
delete from platform.credit_balances where tenant_id in (select id from gone);
delete from platform.ontology_bindings where tenant_id in (select id from gone);
delete from platform.ontology_proposal_items where tenant_id in (select id from gone);
delete from platform.ontology_versions where tenant_id in (select id from gone);
delete from platform.dataset_versions where tenant_id in (select id from gone);
delete from platform.datasets       where tenant_id in (select id from gone);
delete from platform.briefs         where tenant_id in (select id from gone);
delete from platform.secret_versions where tenant_id in (select id from gone);
delete from platform.ai_keys where tenant_id in (select id from gone);
delete from platform.api_tokens where tenant_id in (select id from gone);
delete from platform.pipelines where tenant_id in (select id from gone);
delete from platform.conversation_messages where tenant_id in (select id from gone);
delete from platform.conversations where tenant_id in (select id from gone);
delete from platform.webhook_events where tenant_id in (select id from gone);  -- replica mode skips the FK cascade
delete from platform.connections    where tenant_id in (select id from gone);
delete from audit.audit_events      where tenant_id in (select id from gone);
delete from platform.invitations    where tenant_id in (select id from gone);
delete from platform.notify_prefs   where tenant_id in (select id from gone);  -- replica mode skips the FK cascade
delete from platform.memberships    where tenant_id in (select id from gone);
delete from platform.state_transitions where tenant_id in (select id from gone);
delete from platform.outbox         where tenant_id in (select id from gone);
delete from platform.idempotency_keys where tenant_id in (select id from gone);
delete from platform.jobs           where tenant_id in (select id from gone);
delete from platform.tenants        where id in (select id from gone);
delete from platform.free_usage     where month like 'zz%' or counter = 'nic_tx_raw';  -- test_freetier's fake months and NIC reading (dev has no NIC file)
delete from platform.consents       where user_sub like 'google:zz-test-%';  -- tests/idp.py identities
delete from platform.waitlist       where email like 'zz-%@example.com' or email like 't-%@example.com';
delete from platform.signup_allow   where added_by = 'zz_test';
commit;
