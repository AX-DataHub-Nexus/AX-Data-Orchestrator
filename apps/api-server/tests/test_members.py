"""Invitations, roles and the audit chain end to end: real BFF sessions, real Postgres, real SMTP (Mailpit)."""
import os
import re
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

import idp
from udcp import session
from udcp.main import app
from udcp.provisioning import system_engine

pytestmark = pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
client = TestClient(app, raise_server_exceptions=False)
MAILPIT = f"http://127.0.0.1:{os.environ.get('MAILPIT_PORT', '18025')}"


@pytest.fixture
def user():
    made = []

    def make():
        u = idp.User()
        made.append(u)
        return u
    yield make
    for u in made:
        u.delete()


def h(u, tid=None):
    """A person's request: the BFF session cookie plus the CSRF header the console sends (ADR-0015 §3)."""
    return {"Cookie": f"{session.SID_COOKIE}={u.token()}", "X-CSRF": "1"} | ({"X-Tenant-Id": str(tid)} if tid else {})


def workspace(owner) -> str:
    r = client.post("/api/v1/tenants", headers=h(owner), json={"slug": "zz_test_" + uuid.uuid4().hex[:12], "name": "팀"})
    assert r.status_code == 201
    return r.json()["id"]


def invite_token(email: str) -> str:
    for _ in range(20):  # delivery to Mailpit is async
        msgs = httpx.get(f"{MAILPIT}/api/v1/search", params={"query": f'to:"{email}"'}).json()["messages"]
        if msgs:
            body = httpx.get(f"{MAILPIT}/api/v1/message/{msgs[0]['ID']}").json()["Text"]
            return re.search(r"#token=([A-Za-z0-9_-]+)", body).group(1)
        time.sleep(0.25)
    raise AssertionError("invitation mail not delivered")


def invite(owner, tid, email, role="editor"):
    r = client.post("/api/v1/invitations", headers=h(owner, tid), json={"email": email, "role": role})
    assert r.status_code == 201, r.text
    return r.json()


def test_invite_accept_flow_and_mail(user):
    owner, guest = user(), user()
    tid = workspace(owner)
    invite(owner, tid, guest.email, "editor")
    token = invite_token(guest.email)
    assert "token" not in client.get("/api/v1/invitations", headers=h(owner, tid)).text  # never listed back

    r = client.post("/api/v1/invitations/accept", headers=h(guest), json={"token": token})
    assert r.status_code == 200 and r.json() == {"tenant_id": tid, "role": "editor"}
    members = {m["email"]: m["role"] for m in client.get("/api/v1/members", headers=h(owner, tid)).json()}
    assert members == {owner.email: "owner", guest.email: "editor"}
    # single use
    r = client.post("/api/v1/invitations/accept", headers=h(guest), json={"token": token})
    assert r.status_code == 400 and r.json()["error_code"] == "VAL.INVITATION_INVALID"


def test_invitation_bound_to_invited_email(user):
    owner, guest, stranger = user(), user(), user()
    tid = workspace(owner)
    invite(owner, tid, guest.email)
    token = invite_token(guest.email)
    r = client.post("/api/v1/invitations/accept", headers=h(stranger), json={"token": token})
    assert r.status_code == 400 and r.json()["error_code"] == "VAL.INVITATION_INVALID"
    assert client.get("/api/v1/tenants/current", headers=h(stranger, tid)).status_code == 403


def test_revoked_invitation_cannot_be_used(user):
    owner, guest = user(), user()
    tid = workspace(owner)
    inv = invite(owner, tid, guest.email)
    token = invite_token(guest.email)
    assert client.delete(f"/api/v1/invitations/{inv['id']}", headers=h(owner, tid)).status_code == 204
    assert client.post("/api/v1/invitations/accept", headers=h(guest), json={"token": token}).status_code == 400


def join(owner, tid, u, role):
    invite(owner, tid, u.email, role)
    assert client.post("/api/v1/invitations/accept", headers=h(u), json={"token": invite_token(u.email)}).status_code == 200


def test_role_rules(user):
    owner, admin, editor = user(), user(), user()
    tid = workspace(owner)
    join(owner, tid, admin, "admin")
    join(owner, tid, editor, "viewer")
    # editors/viewers cannot manage
    r = client.post("/api/v1/invitations", headers=h(editor, tid), json={"email": "x@example.com", "role": "viewer"})
    assert r.status_code == 403
    # admin can promote viewer -> editor, but not to admin/owner, and cannot touch the owner
    assert client.patch(f"/api/v1/members/{_sub(editor)}", headers=h(admin, tid), json={"role": "editor"}).status_code == 200
    assert client.patch(f"/api/v1/members/{_sub(editor)}", headers=h(admin, tid), json={"role": "admin"}).status_code == 403
    assert client.delete(f"/api/v1/members/{_sub(owner)}", headers=h(admin, tid)).status_code == 403
    # admin cannot invite another admin
    r = client.post("/api/v1/invitations", headers=h(admin, tid), json={"email": "y@example.com", "role": "admin"})
    assert r.status_code == 403
    # the last owner can neither leave nor be demoted
    r = client.delete(f"/api/v1/members/{_sub(owner)}", headers=h(owner, tid))
    assert r.status_code == 409 and r.json()["error_code"] == "TENANT.LAST_OWNER"
    r = client.patch(f"/api/v1/members/{_sub(owner)}", headers=h(owner, tid), json={"role": "admin"})
    assert r.status_code == 409
    # once there is a second owner, the first may step down; a member may leave
    assert client.patch(f"/api/v1/members/{_sub(admin)}", headers=h(owner, tid), json={"role": "owner"}).status_code == 200
    assert client.patch(f"/api/v1/members/{_sub(owner)}", headers=h(owner, tid), json={"role": "viewer"}).status_code == 200
    assert client.delete(f"/api/v1/members/{_sub(editor)}", headers=h(editor, tid)).status_code == 204
    assert client.get("/api/v1/tenants/current", headers=h(editor, tid)).status_code == 403


def _sub(u) -> str:
    return client.get("/api/v1/me", headers=h(u)).json()["sub"]


def test_audit_chain_records_and_detects_tampering(user):
    owner, guest = user(), user()
    tid = workspace(owner)
    join(owner, tid, guest, "viewer")
    r = client.get("/api/v1/audit-events?verify=true", headers=h(owner, tid)).json()
    assert r["chain_intact"] is True
    assert [e["action"] for e in reversed(r["events"])] == ["tenant.created", "invitation.created", "member.joined"]
    quick = client.get("/api/v1/audit-events?limit=6&verify=false", headers=h(owner, tid)).json()
    assert quick["chain_intact"] is None and len(quick["events"]) == 3  # the overview's list skips the re-hash
    assert client.get("/api/v1/audit-events", headers=h(guest, tid)).status_code == 403  # viewers cannot read audit

    e = os.environ  # superuser edit simulates an attacker with DB access; the app role has no UPDATE at all
    admin = create_engine(f"postgresql+psycopg://{e['PG_ADMIN_USER']}:{e['PG_ADMIN_PASSWORD']}@127.0.0.1:{e['PG_PORT']}/{e['PG_DATABASE']}")
    with admin.begin() as c:
        c.execute(text("update audit.audit_events set detail = '{\"role\": \"owner\"}' where tenant_id = :t and seq = 3"), {"t": tid})
    r = client.get("/api/v1/audit-events?verify=true", headers=h(owner, tid)).json()
    assert r["chain_intact"] is False and r["first_broken_seq"] == 3
    admin.dispose()


def test_my_devices_lists_and_ends_only_my_sessions():
    u, other = idp.User(), idp.User()
    try:
        devices = client.get("/api/v1/me/devices", headers=h(u)).json()
        sid, first = devices[0]["sessions"][0]["id"], u.token()  # public id is sha256(sid); the raw sid stays private
        assert devices[0]["current"] is True and sid == session._h(first)
        assert client.delete("/api/v1/me/sessions/../x", headers=h(u)).status_code in (404, 422)
        r = client.delete(f"/api/v1/me/sessions/{sid}", headers=h(other))  # someone else's id: only your own index
        assert r.status_code == 404
        assert any(s["id"] == sid for d in client.get("/api/v1/me/devices", headers=h(u)).json() for s in d["sessions"])
        second = idp.User()
        second.id, second.email = u.id, u.email  # the same person on a second device
        h2 = h(second)
        assert len(client.get("/api/v1/me/devices", headers=h(u)).json()) == 2
        assert client.delete(f"/api/v1/me/sessions/{sid}", headers=h2).status_code == 204  # end the first device
        assert client.get("/api/v1/me", headers={"Cookie": f"{session.SID_COOKIE}={first}"}).status_code == 401
        assert client.get("/api/v1/me", headers=h2).status_code == 200
        assert client.delete("/api/v1/me/sessions", headers=h2).status_code == 204  # sign out everywhere
        assert client.get("/api/v1/me", headers=h2).status_code == 401
    finally:
        u.delete()
        other.delete()


def test_pruned_audit_keeps_a_verifiable_chain(user, monkeypatch):
    """Retention (0021): old events go, the anchor keeps the chain checkable, and new events continue from it."""
    from udcp import worker
    owner = user()
    tid = workspace(owner)
    client.post("/api/v1/invitations", headers=h(owner, tid), json={"email": "zz-prune@example.com", "role": "viewer"})
    monkeypatch.setattr(worker, "KEEP_AUDIT", "0 days")
    assert worker.prune_audit(only=tid) >= 2
    r = client.get("/api/v1/audit-events?verify=true", headers=h(owner, tid)).json()
    assert r["events"] == [] and r["chain_intact"] is True
    client.post("/api/v1/invitations", headers=h(owner, tid), json={"email": "zz-prune2@example.com", "role": "viewer"})
    r = client.get("/api/v1/audit-events?verify=true", headers=h(owner, tid)).json()
    assert r["events"][0]["seq"] == 3 and r["chain_intact"] is True  # continues after the anchor (seq 1-2 pruned)


def test_invitations_are_capped_per_day_and_while_open(user, monkeypatch):
    import udcp.members as members
    owner = user()
    tid = workspace(owner)
    monkeypatch.setattr(members, "MAX_PENDING_INVITES", 1)
    invite(owner, tid, f"zz-cap-{uuid.uuid4().hex[:6]}@example.com", "viewer")
    r = client.post("/api/v1/invitations", headers=h(owner, tid), json={"email": "zz-cap2@example.com", "role": "viewer"})
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.OPEN_INVITES"
    monkeypatch.setattr(members, "INVITES_PER_DAY", 1)  # this workspace already sent one today
    r = client.post("/api/v1/invitations", headers=h(owner, tid), json={"email": "zz-cap3@example.com", "role": "viewer"})
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.DAILY_INVITES"


def test_invitations_are_capped_per_recipient_and_service_wide(user, monkeypatch):
    import udcp.members as members
    owner = user()
    tid, other = workspace(owner), workspace(owner)
    to = f"zz-rcpt-{uuid.uuid4().hex[:8]}@example.com"
    monkeypatch.setattr(members, "INVITES_PER_RECIPIENT", 1)
    invite(owner, tid, to, "viewer")
    r = client.post("/api/v1/invitations", headers=h(owner, other), json={"email": to.upper(), "role": "viewer"})
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.DAILY_INVITES_TO_ADDRESS"  # same address from another workspace
    monkeypatch.setattr(members, "INVITES_SERVICE_PER_DAY", 0)
    r = client.post("/api/v1/invitations", headers=h(owner, other), json={"email": f"zz-svc-{uuid.uuid4().hex[:8]}@example.com", "role": "viewer"})
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.DAILY_INVITES"


def test_workspace_creation_has_a_service_wide_daily_cap(user, monkeypatch):
    import udcp.tenants as tenants
    monkeypatch.setattr(tenants, "TENANTS_SERVICE_PER_DAY", 0)
    r = client.post("/api/v1/tenants", headers=h(user()), json={"slug": "zz_test_" + uuid.uuid4().hex[:12], "name": "팀"})
    assert r.status_code == 429 and r.json()["error_code"] == "RATE.DAILY_WORKSPACES"


def test_a_taken_slug_does_not_use_up_the_service_wide_cap(user, monkeypatch):
    import udcp.tenants as tenants
    took = []
    monkeypatch.setattr(tenants.ratelimit, "take", lambda *a: took.append(a) or True)
    slug = "zz_test_" + uuid.uuid4().hex[:12]
    got = [client.post("/api/v1/tenants", headers=h(user()), json={"slug": slug, "name": "팀"}).status_code for _ in range(3)]
    assert got == [201, 409, 409] and sum(a[1] == "tenant_create" for a in took) == 1


def test_parallel_creates_cannot_pass_the_workspace_cap(user, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    import udcp.tenants as tenants
    owner = user()
    monkeypatch.setattr(tenants, "MAX_OWNED_TENANTS", 1)
    hdr = h(owner)
    def make(_):
        return client.post("/api/v1/tenants", headers=hdr,
                           json={"slug": "zz_test_" + uuid.uuid4().hex[:12], "name": "팀"}).status_code
    with ThreadPoolExecutor(5) as pool:
        codes = sorted(pool.map(make, range(5)))
    assert codes == [201, 403, 403, 403, 403]


def test_stepping_down_as_owner_does_not_free_a_workspace_slot(user, monkeypatch):
    import udcp.tenants as tenants
    owner, partner = user(), user()
    monkeypatch.setattr(tenants, "MAX_OWNED_TENANTS", 1)
    tid = client.post("/api/v1/tenants", headers=h(owner), json={"slug": "zz_test_" + uuid.uuid4().hex[:12], "name": "팀"}).json()["id"]
    with system_engine().begin() as s:  # a co-owner joins, then the creator becomes an admin
        s.execute(text("insert into platform.memberships (tenant_id, user_sub, email, role) values (:t, :u, :e, 'owner')"),
                  {"t": tid, "u": partner.id, "e": partner.email})
        s.execute(text("update platform.memberships set role = 'admin' where tenant_id = :t and user_sub = :u"), {"t": tid, "u": owner.id})
    r = client.post("/api/v1/tenants", headers=h(owner), json={"slug": "zz_test_" + uuid.uuid4().hex[:12], "name": "둘째"})
    assert r.status_code == 403


def test_invitation_mail_failure_is_a_clear_error_and_rolls_back(user, monkeypatch):
    from udcp import mail
    owner = user()
    tid = workspace(owner)
    monkeypatch.setattr(mail, "SMTP_PORT", 1)  # nothing listens: the mail server is down
    r = client.post("/api/v1/invitations", headers=h(owner, tid), json={"email": "zz-down@example.com", "role": "viewer"})
    assert r.status_code == 502 and r.json()["error_code"] == "NET.MAIL_FAILED" and r.json()["retryable"]
    assert r.json()["error_message"] == "메일을 보내지 못했어요. 잠시 후 다시 시도해 주세요."
    assert client.get("/api/v1/invitations", headers=h(owner, tid)).json() == []  # no dangling invitation


def _bcc(addr: str, subject_part: str) -> list[dict]:
    for _ in range(20):
        msgs = httpx.get(f"{MAILPIT}/api/v1/search", params={"query": f'bcc:"{addr}"'}).json()["messages"]
        if got := [m for m in msgs if subject_part in m["Subject"]]:
            return got
        time.sleep(0.25)
    return []


def test_membership_mails_are_best_effort(user, monkeypatch):
    """Accepted -> the inviter, removed -> the removed person, deletion scheduled -> the owners. A failing mail never
    fails the action; the relay keeps going and sends it on a later sweep."""
    from udcp import mail, notify
    owner, guest = user(), user()
    tid = workspace(owner)
    join(owner, tid, guest, "viewer")
    for _ in range(50):  # relay takes 200 rows a pass; earlier tests leave a backlog ahead of this event
        if not notify.relay():
            break
    assert _bcc(owner.email, "초대를 수락했어요")

    monkeypatch.setattr(mail, "SMTP_PORT", 1)  # mail down for the next two actions
    assert client.delete(f"/api/v1/members/{_sub(guest)}", headers=h(owner, tid)).status_code == 204
    slug = client.get("/api/v1/tenants/current", headers=h(owner, tid)).json()["slug"]
    r = client.post("/api/v1/tenants/current/delete", headers=h(owner, tid), json={"confirm": slug})
    assert r.status_code == 200
    notify.relay()  # failures are logged and the events reopened, never raised
    monkeypatch.undo()
    notify.relay()
    assert _bcc(guest.email, "제외됐어요")
    got = _bcc(owner.email, "삭제가 예약됐어요")
    assert got
    text_body = httpx.get(f"{MAILPIT}/api/v1/message/{got[0]['ID']}").json()["Text"]
    assert r.json()["delete_after"][:10] in text_body
