"""Egress TLS with a pinned IP (security review S1): the certificate must be checked against the host name the
tenant gave (sent as SNI), never against the IP we pinned. Real TLS server on loopback, real httpx; only the trust
store is swapped for a throwaway CA so the success path can be shown too."""
import functools
import ipaddress
import socket
import ssl
import threading
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from udcp import egress


def _cert(ca_key, ca_name, sans, key):
    ski = x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key())
    now = datetime.now(timezone.utc)
    return (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "leaf")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName(sans), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(ski), critical=False)
            .sign(ca_key, hashes.SHA256()))


class Ok(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def tls(tmp_path_factory):
    """Yield (serve(sans) -> port, client verify context trusting only the test CA)."""
    d = tmp_path_factory.mktemp("tls")
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "udcp egress test CA")])
    now = datetime.now(timezone.utc)
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(1).not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False, key_agreement=False,
                                       encipher_only=False, decipher_only=False), critical=True)
          .sign(ca_key, hashes.SHA256()))
    servers = []

    def serve(sans) -> int:
        key = ec.generate_private_key(ec.SECP256R1())
        leaf, k = d / f"leaf{len(servers)}.pem", d / f"key{len(servers)}.pem"
        leaf.write_bytes(_cert(ca_key, ca_name, sans, key).public_bytes(serialization.Encoding.PEM))
        k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                        serialization.NoEncryption()))
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(leaf, k)
        srv = ThreadingHTTPServer(("127.0.0.1", 0), Ok)
        srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return srv.server_address[1]

    client_ctx = ssl.create_default_context(cadata=ca.public_bytes(serialization.Encoding.PEM).decode())
    yield serve, client_ctx
    for s in servers:
        s.shutdown()


@pytest.fixture
def pinned(monkeypatch, tls):
    """Every name resolves to 127.0.0.1 (as a rebinding or hostile DNS answer would); httpx trusts the test CA."""
    serve, ctx = tls
    real = socket.getaddrinfo
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: real("127.0.0.1", port, *a, **k))
    monkeypatch.setattr(egress.httpx, "Client", functools.partial(httpx.Client, verify=ctx))

    def get(name: str, sans) -> egress.Reply:
        port = serve(sans)
        monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"{name}:{port}")
        return egress.get(f"https://{name}:{port}/", {})
    return get


def test_certificate_for_the_requested_name_is_accepted(pinned):
    assert pinned("api.good.example", [x509.DNSName("api.good.example")]).status == 200


@pytest.mark.parametrize("sans", [
    [x509.DNSName("other.example")],                            # valid cert, wrong name
    [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))],        # valid for the pinned IP only: must still fail
])
def test_certificate_not_for_the_requested_name_is_rejected(pinned, sans):
    with pytest.raises(httpx.ConnectError) as e:
        pinned("api.good.example", sans)
    assert "hostname mismatch" in str(e.value).lower() or "ip address mismatch" in str(e.value).lower()
