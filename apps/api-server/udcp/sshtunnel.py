"""SSH tunnel through a customer's bastion to a private database (ADR-0012 §1).

UDCP makes an Ed25519 key pair per connection: the private key is sealed with the connection's secret, the public key
is shown so the customer adds it to authorized_keys. No password SSH. The bastion's host key is pinned after the
operator confirms the fingerprint seen on the first test; a different key afterwards is refused.

The tunnel lives only for one probe/query: a loopback listener that accepts exactly one connection (the driver's)
and forwards it over a direct-tcpip channel. The bastion address goes through the egress guard like any other host.
"""
import base64
import hashlib
import hmac
import io
import select
import socket
import threading
import time
from contextlib import contextmanager
from typing import TYPE_CHECKING

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from . import egress

if TYPE_CHECKING:
    import paramiko

DEADLINE = 10.0  # wall clock for TCP + SSH handshake + auth + opening the channel
LIFETIME = 130.0  # the whole forwarded session: above the 120 s statement_timeout of the longest probe
ACCEPT = 5.0  # the driver connects right after we yield


class HostKeyUnknown(Exception):
    """First contact: show this fingerprint to the operator before trusting the bastion."""
    def __init__(self, fingerprint: str):
        super().__init__("bastion host key not pinned")
        self.fingerprint = fingerprint


class HostKeyChanged(HostKeyUnknown):
    """The bastion presented a different key than the pinned one: possible interception."""


class KeyRejected(Exception):
    """The bastion refused our public key (not in authorized_keys yet, or a different user)."""


def keypair() -> tuple[str, str]:
    """-> (private key, OpenSSH PEM; public key, one authorized_keys line)"""
    k = Ed25519PrivateKey.generate()
    private = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.OpenSSH,
                              serialization.NoEncryption()).decode()
    public = k.public_key().public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH).decode()
    return private, f"{public} udcp"


def fingerprint(key: "paramiko.PKey") -> str:
    """The form `ssh-keygen -lf` prints, so the customer can compare it on the bastion."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def _pump(chan: "paramiko.Channel", sock: socket.socket, end: float) -> None:
    try:
        while time.monotonic() < end:  # a bastion trickling bytes cannot hold the worker past the lifetime
            r, _, _ = select.select([chan, sock], [], [], max(0.1, end - time.monotonic()))
            if not r:
                return
            for src, dst in ((sock, chan), (chan, sock)):
                if src in r:
                    data = src.recv(65536)
                    if not data:
                        return
                    dst.sendall(data)
    except (OSError, ValueError):  # ValueError: the transport closed under select
        return
    finally:
        chan.close()
        sock.close()


@contextmanager
def tunnel(cfg: dict, secret: dict):
    """Yield the local port that reaches cfg['host']:cfg['port'] as the bastion sees it."""
    import paramiko  # about 8 MiB: loaded by the first tunnel, not at boot

    ssh, deadline = cfg["ssh"], time.monotonic() + DEADLINE
    left = lambda: max(0.1, deadline - time.monotonic())  # noqa: E731
    ip = egress.pin(ssh["host"], ssh["port"], plain=False)  # SSH is encrypted; private bastions need the allowlist
    sock = socket.create_connection((ip, ssh["port"]), timeout=min(5.0, left()))
    try:
        t = paramiko.Transport(sock)
    except Exception:
        sock.close()
        raise
    listener, end = None, time.monotonic() + LIFETIME
    # one timer for the whole budget: per-stage timeouts alone would let each stage take the full 10 s
    killer = threading.Timer(DEADLINE, t.close)
    killer.daemon = True
    killer.start()
    try:
        t.banner_timeout = t.handshake_timeout = left()
        t.start_client(timeout=left())
        seen = fingerprint(t.get_remote_server_key())
        pinned = ssh.get("host_key")
        if not pinned:
            raise HostKeyUnknown(seen)
        if not hmac.compare_digest(seen, pinned):
            raise HostKeyChanged(seen)
        if not secret.get("ssh_key"):
            raise KeyRejected()
        t.auth_timeout = left()
        try:
            t.auth_publickey(ssh["user"], paramiko.Ed25519Key.from_private_key(io.StringIO(secret["ssh_key"])))
        except paramiko.AuthenticationException:
            raise KeyRejected() from None
        # the DB host is resolved by the bastion inside the customer's network: that is the point of the tunnel
        chan = t.open_channel("direct-tcpip", (cfg["host"], cfg["port"]), ("127.0.0.1", 0), timeout=left())
        listener = socket.create_server(("127.0.0.1", 0), backlog=1)
        listener.settimeout(ACCEPT)
        killer.cancel()
        killer = threading.Timer(LIFETIME, t.close)  # hard stop for the forwarded session
        killer.daemon = True
        killer.start()

        def accept_one():
            try:
                c, _ = listener.accept()  # exactly one: no other local process can ride this tunnel afterwards
            except OSError:
                chan.close()
                return
            finally:
                listener.close()
            _pump(chan, c, end)
        threading.Thread(target=accept_one, daemon=True).start()
        yield listener.getsockname()[1]
    finally:
        killer.cancel()
        if listener:
            listener.close()
        t.close()
