"""Inbound webhooks: signed JSON is stored once per body, a bad signature and an unknown hook look the same."""
import json
import os
import uuid

import pytest

import kc
from test_connections import client, run_test, user  # noqa: F401  (user is a fixture)
from test_members import h, workspace
from udcp.webhooks import signature

pytestmark = pytest.mark.skipif(not kc.reachable(), reason="SKIPPED: Keycloak not reachable (make up)")
SECRET = "whsec-" + "x" * 30


def hook(owner, tid, secret=SECRET, status=201):
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": "webhook", "name": "w-" + os.urandom(3).hex(), "secret": {"value": secret}})
    assert r.status_code == status, r.text
    return r.json()


def send(cid, body: bytes, secret=SECRET, header="X-Hub-Signature-256"):
    return client.post(f"/api/v1/hooks/{cid}", content=body, headers={header: signature(secret, body),
                                                                        "Content-Type": "application/json"})


def test_signed_events_are_stored_once_and_connect_the_hook(user):  # noqa: F811
    owner = user()
    tid = workspace(owner)
    c = hook(owner, tid)
    assert SECRET not in json.dumps(c) and c["state"] == "CONFIGURED"
    r = run_test(owner, tid, c["id"])
    assert (r["result"], r["error_code"]) == ("CONNECTION_FAILED", "NET.NO_EVENTS")
    body = json.dumps({"event": "order.paid", "id": 7}).encode()
    assert send(c["id"], body).json() == {"stored": True}
    assert send(c["id"], body).json() == {"stored": False}  # a replay is acknowledged, not stored twice
    assert send(c["id"], b'{"x": 1}', header="X-Signature-256").status_code == 202
    conn = next(x for x in client.get("/api/v1/connections", headers=h(owner, tid)).json() if x["id"] == c["id"])
    assert conn["state"] == "CONNECTED"
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"
    cat = client.post(f"/api/v1/connections/{c['id']}/catalog", headers=h(owner, tid)).json()
    item = cat["groups"][0]["items"][0]
    assert item["rows"] == 2 and [x["name"] for x in item["columns"]] == ["x"]


def test_bad_signature_unknown_hook_and_bad_bodies_are_refused(user):  # noqa: F811
    owner = user()
    tid = workspace(owner)
    c = hook(owner, tid)
    body = b'{"a": 1}'
    bad = send(c["id"], body, secret="wrong-secret-wrong-secret-0")
    unknown = send(uuid.uuid4(), body)
    assert bad.status_code == unknown.status_code == 401
    assert bad.json()["error_code"] == unknown.json()["error_code"] == "AUTH.INVALID_CREDENTIALS"
    assert client.post(f"/api/v1/hooks/{c['id']}", content=body).status_code == 401  # unsigned
    assert send(c["id"], b"not json").status_code == 422
    assert send(c["id"], b'{"a": "\\u0000"}').status_code == 422
    assert send(c["id"], b'{"a": "' + b"x" * (256 * 1024) + b'"}').status_code == 422
    hook(owner, tid, secret="short", status=422)  # a guessable signing secret is refused
    other = client.post("/api/v1/connections", headers=h(owner, tid), json={  # outbound settings make no sense here
        "preset": "webhook", "name": "w", "config": {"endpoint": "https://x"}, "secret": {"value": SECRET}})
    assert other.status_code == 422
    r = client.post("/api/v1/datasets", headers=h(owner, tid), json={"connection_id": c["id"], "name": "d", "path": "/"})
    assert r.status_code == 422


def test_malformed_signature_is_a_401_not_a_500(user):  # noqa: F811
    owner = user()
    tid = workspace(owner)
    c = hook(owner, tid)
    for bad in ("é".encode("latin-1"), b"sha256=" + b"z" * 64, b"sha1=abc"):  # raw bytes, as a raw client sends
        r = client.post(f"/api/v1/hooks/{c['id']}", content=b"{}", headers={"X-Hub-Signature-256": bad})
        assert r.status_code == 401, bad


def test_oracle_pin_refuses_any_other_host():
    import socket
    from udcp import egress, oracleprobe
    oracleprobe._pins.map = {"db.example.com": "127.0.0.1"}
    try:
        assert oracleprobe._pinned_getaddrinfo("db.example.com", 1521)[0][4][0] == "127.0.0.1"
        with pytest.raises(egress.Blocked):
            socket.getaddrinfo("10.0.0.5", 1521)  # a listener redirect never reaches an unchecked address
    finally:
        oracleprobe._pins.map = {}


def test_parallel_events_to_a_new_hook_do_not_deadlock(user):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor
    owner = user()
    tid = workspace(owner)
    c = hook(owner, tid)  # CONFIGURED: the first events also move it to CONNECTED under the row lock
    bodies = [json.dumps({"n": i}).encode() for i in range(12)]
    with ThreadPoolExecutor(6) as pool:
        codes = list(pool.map(lambda b: send(c["id"], b).status_code, bodies))
    assert codes == [202] * 12
    conn = next(x for x in client.get("/api/v1/connections", headers=h(owner, tid)).json() if x["id"] == c["id"])
    assert conn["state"] == "CONNECTED"
