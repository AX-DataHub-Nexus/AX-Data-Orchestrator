"""Workspace deletion: schedule (owner, typed slug) -> closed -> restore, or the worker purges it after the grace period."""
import uuid

import pytest
from sqlalchemy import text

import idp
from test_connections import client, user  # noqa: F401  (user is a fixture)
from test_members import h, workspace
from udcp import worker
from udcp.provisioning import system_engine

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")


def _slug(owner, tid):
    return client.get("/api/v1/tenants/current", headers=h(owner, tid)).json()["slug"]


def _conn(owner, tid):
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "custom_rest", "name": "c-" + uuid.uuid4().hex[:6], "auth_type": "bearer",
        "config": {"endpoint": "https://api.example.com", "test_path": "/ok"}, "secret": {"value": "s3cret-value"}})
    assert r.status_code == 201, r.text


def test_schedule_closes_the_workspace_and_the_owner_can_restore(user):  # noqa: F811
    owner = user()
    tid = workspace(owner)
    wrong = client.post("/api/v1/tenants/current/delete", headers=h(owner, tid), json={"confirm": "nope"})
    assert wrong.status_code == 422 and wrong.json()["error_code"] == "VAL.INVALID_INPUT"
    r = client.post("/api/v1/tenants/current/delete", headers=h(owner, tid), json={"confirm": _slug(owner, tid)})
    assert r.status_code == 200 and r.json()["state"] == "DELETION_SCHEDULED", r.text
    closed = client.get("/api/v1/connections", headers=h(owner, tid))
    assert closed.status_code == 409 and closed.json()["error_code"] == "TENANT.DELETION_SCHEDULED"
    cur = client.get("/api/v1/tenants/current", headers=h(owner, tid)).json()
    assert cur["state"] == "DELETION_SCHEDULED" and cur["delete_after"]
    ms = client.get("/api/v1/me", headers=h(owner)).json()["memberships"]
    assert any(m["tenant_id"] == tid and m["state"] == "DELETION_SCHEDULED" for m in ms)
    assert client.post("/api/v1/tenants/current/restore", headers=h(owner, tid)).status_code == 200
    assert client.get("/api/v1/connections", headers=h(owner, tid)).status_code == 200
    with system_engine().begin() as s:
        moves = s.execute(text("select from_state, to_state from platform.state_transitions where entity_type = 'tenant' "
                               "and entity_id = :t order by created_at"), {"t": tid}).all()
    assert [tuple(m) for m in moves] == [("ACTIVE", "DELETION_SCHEDULED"), ("DELETION_SCHEDULED", "ACTIVE")]


def test_worker_purges_after_the_grace_period(user):  # noqa: F811
    owner = user()
    tid = workspace(owner)
    _conn(owner, tid)
    import os
    from sqlalchemy import create_engine
    layer = f"t_{_slug(owner, tid)}_mart"  # ADR-0007 data layer; such schemas are owned by udcp_owner
    e = os.environ
    admin = create_engine(f"postgresql+psycopg://{e['PG_ADMIN_USER']}:{e['PG_ADMIN_PASSWORD']}@127.0.0.1:{e['PG_PORT']}/{e['PG_DATABASE']}")
    with admin.begin() as c:
        c.execute(text(f'create schema "{layer}" authorization udcp_owner'))
    from udcp import storage
    orphan = f"data/{tid}/{uuid.uuid4()}/{uuid.uuid4()}.jsonl.gz"  # no dataset_versions row points to it
    storage.put(orphan, b"x")
    assert client.post("/api/v1/tenants/current/delete", headers=h(owner, tid), json={"confirm": _slug(owner, tid)}).status_code == 200
    worker.purge_tenants()  # not due yet: nothing happens
    with system_engine().begin() as s:
        assert s.execute(text("select state from platform.tenants where id = :t"), {"t": tid}).scalar_one() == "DELETION_SCHEDULED"
        s.execute(text("update platform.tenants set delete_after = now() - interval '1 second' where id = :t"), {"t": tid})
    assert worker.purge_tenants() >= 1
    with system_engine().begin() as s:
        state, slug = s.execute(text("select state, slug from platform.tenants where id = :t"), {"t": tid}).one()
        left = {t: s.execute(text(f"select count(*) from platform.{t} where tenant_id = :t"), {"t": tid}).scalar_one()
                for t in ("memberships", "connections", "secret_versions")}
    assert state == "DELETED" and slug.startswith("zdel_")
    assert storage.keys(f"data/{tid}/") == []  # purged by prefix, orphans included
    assert left == {"memberships": 0, "connections": 0, "secret_versions": 0}
    with admin.connect() as c:
        assert c.execute(text("select count(*) from pg_namespace where nspname = :n"), {"n": layer}).scalar() == 0
    admin.dispose()
    assert all(m["tenant_id"] != tid for m in client.get("/api/v1/me", headers=h(owner)).json()["memberships"])


def test_only_the_owner_can_schedule(user):  # noqa: F811
    owner = user()
    tid = workspace(owner)
    with system_engine().begin() as s:  # demote to admin, keeping another owner so keep_an_owner allows it
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, role) values (:t, :u, 'owner')"),
                  {"t": tid, "u": "other-" + uuid.uuid4().hex[:8]})
        s.execute(text("update platform.memberships set role = 'admin' where tenant_id = :t and user_sub = :u"),
                  {"t": tid, "u": client.get("/api/v1/me", headers=h(owner)).json()["sub"]})
    r = client.post("/api/v1/tenants/current/delete", headers=h(owner, tid), json={"confirm": _slug(owner, tid)})
    assert r.status_code == 403 and r.json()["error_code"] == "PERM.DENIED"


def test_account_deletion_leaves_every_workspace_but_never_orphans_one(user):  # noqa: F811
    owner, member = user(), user()
    tid = workspace(owner)
    member_sub = client.get("/api/v1/me", headers=h(member)).json()["sub"]
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, role) values (:t, :u, 'viewer')"),
                  {"t": tid, "u": member_sub})
    blocked = client.delete("/api/v1/me", headers=h(owner))  # sole owner of a live workspace
    assert blocked.status_code == 409 and blocked.json()["error_code"] == "TENANT.LAST_OWNER"
    assert client.delete("/api/v1/me", headers=h(member)).status_code == 204
    assert client.get("/api/v1/me", headers=h(member)).json()["memberships"] == []
    assert client.post("/api/v1/tenants/current/delete", headers=h(owner, tid), json={"confirm": _slug(owner, tid)}).status_code == 200
    assert client.delete("/api/v1/me", headers=h(owner)).status_code == 204  # a scheduled workspace no longer blocks


def test_every_workspace_table_is_purged_or_kept_on_purpose():
    kept = {"payments", "topups", "credit_ledger", "credit_balances", "ai_usage", "state_transitions",  # billing, evidence
            "account_blocks", "tenants",  # security record; the tombstone
            "notify_prefs"}  # goes with its membership (on delete cascade)
    with system_engine().connect() as c:
        have = set(c.execute(text("""select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
            join pg_attribute a on a.attrelid = c.oid and a.attname = 'tenant_id'
            where n.nspname = 'platform' and c.relkind in ('r', 'p')""")).scalars())
    assert have - set(worker.PURGE_TABLES) - kept == set()
