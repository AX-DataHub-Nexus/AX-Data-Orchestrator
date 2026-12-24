"""Leftover memberships of identities deleted at Keycloak: real Keycloak (read-only directory client), real Postgres."""
import os

import httpx
import pytest
from sqlalchemy import text

import kc
from test_members import workspace
from udcp import directory
from udcp.provisioning import system_engine


def roles(tid) -> dict:
    with system_engine().connect() as s:
        return dict(s.execute(text("select user_sub, role from platform.memberships where tenant_id = :t"), {"t": tid}).all())


def test_deleted_identity_leaves_its_workspaces_but_never_the_last_owner(monkeypatch):
    if not kc.reachable():
        pytest.skip("SKIPPED: Keycloak not reachable (make up)")
    if not os.environ.get("KEYCLOAK_DIRECTORY_CLIENT_SECRET"):
        pytest.skip("SKIPPED: KEYCLOAK_DIRECTORY_CLIENT_SECRET not set (make env && make keycloak-sync)")
    owner, gone, sole = kc.User(), kc.User(), kc.User()
    shared, alone = workspace(owner), workspace(sole)
    with system_engine().begin() as s:
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'editor')"),
                  {"t": shared, "u": gone.id, "e": gone.email})
    gone.delete()
    sole.delete()
    # only this test's members are looked at, so the pass is deterministic
    monkeypatch.setattr(directory, "BATCH", 10_000)
    real = directory.deleted_subjects
    monkeypatch.setattr(directory, "deleted_subjects", lambda subs, tok: real([x for x in subs if x in (owner.id, gone.id, sole.id)], tok))
    try:
        assert directory.sweep_deleted(force=True) == 1
        assert roles(shared) == {owner.id: "owner"}       # the deleted editor is gone, the live owner stays
        assert roles(alone) == {sole.id: "owner"}         # last owner of record stays (UT002)
        with system_engine().connect() as s:
            assert s.execute(text("select count(*) from audit.audit_events where tenant_id = :t and action = 'member.identity_deleted' "
                                  "and target_id = :u"), {"t": shared, "u": gone.id}).scalar() == 1
        # the directory client reads only: it cannot change an identity
        tok = httpx.post(directory.TOKEN, data={"grant_type": "client_credentials", "client_id": directory.CLIENT,
                         "client_secret": os.environ["KEYCLOAK_DIRECTORY_CLIENT_SECRET"]}).json()["access_token"]
        r = httpx.put(f"{directory.ADMIN}/users/{owner.id}", json={"enabled": False}, headers={"Authorization": f"Bearer {tok}"})
        assert r.status_code == 403
    finally:
        owner.delete()
