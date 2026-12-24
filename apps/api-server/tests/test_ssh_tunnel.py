"""SSH tunnel (ADR-0012 §1). A real SSH server (paramiko, in this process) stands in for the customer's bastion and
forwards to the real local PostgreSQL. Not a mock of the tunnel: the client side is the production code."""
import os
import select
import socket
import threading

import paramiko
import pytest

from test_connections import client, run_test, user  # noqa: F401  (user is a fixture)
from test_members import h, workspace
from udcp import sshtunnel

PORT = int(os.environ.get("PG_PORT", "15432"))
READER = os.environ.get("PG_READER_PASSWORD")


class Bastion(paramiko.ServerInterface):
    """Public-key auth for one user, direct-tcpip only (what `AllowTcpForwarding local` gives)."""
    def __init__(self, state):
        self.state = state

    def get_allowed_auths(self, username):
        return "publickey"

    def check_auth_publickey(self, username, key):
        ok = username == "tunnel" and f"{key.get_name()} {key.get_base64()}" == self.state.get("authorized")
        return paramiko.AUTH_SUCCESSFUL if ok else paramiko.AUTH_FAILED

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        self.state["dest"] = destination
        return paramiko.OPEN_SUCCEEDED


def serve(state):
    srv = socket.create_server(("127.0.0.1", 0))

    def handle(conn):
        t = paramiko.Transport(conn)
        t.add_server_key(state["host_key"])
        t.start_server(server=Bastion(state))
        chan = t.accept(10)
        if chan is None:
            return t.close()
        up = socket.create_connection(state["dest"])
        while True:
            r, _, _ = select.select([chan, up], [], [], 10)
            if not r:
                break
            src, dst = (chan, up) if chan in r else (up, chan)
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
        up.close()
        t.close()

    def loop():
        while True:
            try:
                c, _ = srv.accept()
            except OSError:
                return
            threading.Thread(target=handle, args=(c,), daemon=True).start()
    threading.Thread(target=loop, daemon=True).start()
    return srv


@pytest.fixture
def bastion(user, monkeypatch):  # noqa: F811
    state = {"host_key": paramiko.Ed25519Key.from_private_key(__import__("io").StringIO(sshtunnel.keypair()[0]))}
    srv = serve(state)
    port = srv.getsockname()[1]
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{port}")  # only the bastion; the DB is reached through it
    owner = user()
    yield state, port, owner, workspace(owner)
    srv.close()


def make(owner, tid, ssh_port, preset="postgresql"):
    return client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": preset, "name": "private db", "config": {
            "host": "127.0.0.1", "port": PORT, "database": "udcp", "sslmode": "disable",
            "ssh": {"host": "127.0.0.1", "port": ssh_port, "user": "tunnel"}},
        "secret": {"username": "udcp_reader", "password": READER or "x"}})


def pin(owner, tid, cid, fp):
    return client.put(f"/api/v1/connections/{cid}/ssh-host-key", headers=h(owner, tid), json={"fingerprint": fp})


@pytest.mark.skipif(not READER, reason="SKIPPED: PG_READER_PASSWORD not set (make env)")
def test_tunnel_pins_the_bastion_then_logs_in_through_it(bastion):
    state, ssh_port, owner, tid = bastion
    r = make(owner, tid, ssh_port)
    assert r.status_code == 201, r.text
    assert "PRIVATE KEY" not in r.text  # the private key is sealed, never returned
    c = r.json()
    public = c["config"]["ssh"]["public_key"]
    assert public.startswith("ssh-ed25519 ") and public.endswith(" udcp")
    state["authorized"] = public.rsplit(" ", 1)[0]

    first = run_test(owner, tid, c["id"])  # first contact: nothing is sent past the handshake until a person agrees
    fp = sshtunnel.fingerprint(state["host_key"])
    assert first["error_code"] == "NET.SSH_HOST_KEY_UNVERIFIED" and first["ssh_fingerprint"] == fp
    assert pin(owner, tid, c["id"], "SHA256:" + "A" * 43).json()["error_code"] == "VAL.INVALID_INPUT"  # not what we saw
    assert pin(owner, tid, c["id"], fp).json()["config"]["ssh"]["host_key"] == fp

    ok = run_test(owner, tid, c["id"])
    assert ok["result"] == "CONNECTED", ok
    assert state["dest"] == ("127.0.0.1", PORT)  # the bastion, not UDCP, dialled the database

    rotated = client.put(f"/api/v1/connections/{c['id']}/secret", headers=h(owner, tid),
                         json={"secret": {"username": "udcp_reader", "password": READER}}).json()
    assert rotated["config"]["ssh"]["public_key"] == public  # a password change keeps the authorized key
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"

    state["authorized"] = None
    assert run_test(owner, tid, c["id"])["error_code"] == "AUTH.SSH_KEY_REJECTED"

    state["host_key"] = paramiko.Ed25519Key.from_private_key(__import__("io").StringIO(sshtunnel.keypair()[0]))
    changed = run_test(owner, tid, c["id"])
    assert changed["error_code"] == "NET.SSH_HOST_KEY_CHANGED" and changed["ssh_fingerprint"] != fp
    new_fp = changed["ssh_fingerprint"]
    assert pin(owner, tid, c["id"], new_fp).json()["error_code"] == "VAL.INVALID_INPUT"  # replacing must be explicit
    replaced = client.put(f"/api/v1/connections/{c['id']}/ssh-host-key", headers=h(owner, tid),
                          json={"fingerprint": new_fp, "replace": True}).json()  # the owner may
    assert replaced["config"]["ssh"]["host_key"] == new_fp

    moved = client.patch(f"/api/v1/connections/{c['id']}", headers=h(owner, tid), json={"config": {
        "host": "127.0.0.1", "port": PORT, "database": "udcp", "sslmode": "disable",
        "ssh": {"host": "127.0.0.1", "port": ssh_port, "user": "other"}}}).json()
    assert moved["state"] == "NOT_CONFIGURED" and "public_key" not in moved["config"]["ssh"]  # key destroyed with it
    assert pin(owner, tid, c["id"], new_fp).json()["error_code"] == "VAL.INVALID_INPUT"  # seen on the old bastion


def test_tunnel_is_postgres_only_and_bastion_obeys_egress(bastion):
    _, ssh_port, owner, tid = bastion
    assert make(owner, tid, ssh_port, preset="mysql").json()["error_code"] == "VAL.INVALID_INPUT"
    c = make(owner, tid, 2222).json()  # a private bastion that is not allowlisted
    assert run_test(owner, tid, c["id"])["error_code"] == "NET.EGRESS_BLOCKED"
