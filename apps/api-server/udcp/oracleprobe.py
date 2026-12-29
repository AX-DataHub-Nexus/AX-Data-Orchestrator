"""Oracle Database (kind="oracle"): python-oracledb thin mode (pure Python, no Instant Client), login + SELECT 1.

The driver resolves the host itself; a per-thread pin makes that lookup return the IP egress.pin approved, so a
second DNS answer cannot point the login at an internal address. TLS (TCPS) checks the certificate against the
host name; a private CA comes from ca_pem. sslmode=disable is plain TCP for allowlisted internal hosts only.
"""
import socket
import ssl
import threading

from . import egress

_pins = threading.local()
_getaddrinfo = socket.getaddrinfo


def _pinned_getaddrinfo(host, *a, **k):  # only redirects inside probe(), on the calling thread
    pins = getattr(_pins, "map", {})
    if pins and host not in pins:  # a listener REDIRECT to another host never went through egress.pin: refuse it
        raise egress.Blocked("redirect to an unchecked host")
    return _getaddrinfo(pins.get(host, host), *a, **k)


socket.getaddrinfo = _pinned_getaddrinfo
TIMEOUT = 5  # seconds: TCP connect; statements get call_timeout
# shortcut: no overall wall clock around the driver's login (it owns the socket); add one if a slow server shows up


def probe(cfg: dict, secret: dict, then=None):
    host, port = cfg["host"], cfg["port"]
    ip = egress.pin(host, port, plain=cfg["sslmode"] == "disable")
    tls = {} if cfg["sslmode"] == "disable" else {
        "protocol": "tcps", "ssl_server_dn_match": True,
        "ssl_context": ssl.create_default_context(cadata=cfg.get("ca_pem"))}
    import oracledb  # about 15 MiB: loaded by the first Oracle connection, not at boot

    _pins.map = {host: ip}
    try:  # the pin stays for the whole login, so a redirect mid-handshake is checked too
        conn = oracledb.connect(user=secret["username"], password=secret["password"], host=host, port=port,
                                service_name=cfg["database"], tcp_connect_timeout=TIMEOUT, retry_count=0,
                                program="udcp-connection-test", **tls)
    finally:
        _pins.map = {}
    try:
        conn.call_timeout = TIMEOUT * 1000
        with conn.cursor() as cur:
            cur.execute("select 1 from dual")
            cur.fetchone()
        return then(conn) if then else None
    finally:
        conn.close()


# ORA-01017 bad user/password, 28000 locked, 28001 expired; 01045 no CREATE SESSION; 12514/12505 unknown service,
# DPY-6001/6003 the listener does not know the service/SID; DPY-6005 cannot connect (refused, unreachable).
CODES = {"ORA-01017": ("AUTH_FAILED", "AUTH.INVALID_CREDENTIALS"), "ORA-28000": ("AUTH_FAILED", "AUTH.INVALID_CREDENTIALS"),
         "ORA-28001": ("AUTH_FAILED", "AUTH.INVALID_CREDENTIALS"), "ORA-01045": ("PERMISSION_DENIED", "PERM.DENIED"),
         "ORA-12514": ("CONNECTION_FAILED", "VAL.INVALID_CONFIG"), "ORA-12505": ("CONNECTION_FAILED", "VAL.INVALID_CONFIG"),
         "DPY-6001": ("CONNECTION_FAILED", "VAL.INVALID_CONFIG"), "DPY-6003": ("CONNECTION_FAILED", "VAL.INVALID_CONFIG")}


def classify(exc: Exception | None) -> tuple[str, str | None]:
    import oracledb

    if exc is None:
        return "CONNECTED", None
    if isinstance(exc, egress.Blocked):
        return "CONNECTION_FAILED", "NET.EGRESS_BLOCKED"
    if isinstance(exc, socket.gaierror):
        return "CONNECTION_FAILED", "NET.DNS_FAILED"
    if isinstance(exc, ssl.SSLError):
        return "CONNECTION_FAILED", "NET.TLS_FAILED"
    if isinstance(exc, oracledb.Error) and exc.args and hasattr(exc.args[0], "full_code"):
        code, cause = exc.args[0].full_code, exc.__cause__
        if code in CODES:
            return CODES[code]
        if isinstance(cause, oracledb.Error):  # DPY-6005 "cannot connect" wraps the listener's reason (DPY-6001…)
            return classify(cause)
        if isinstance(cause, ssl.SSLError):
            return "CONNECTION_FAILED", "NET.TLS_FAILED"
        if isinstance(cause, (TimeoutError, socket.timeout)):
            return "TIMEOUT", "TIMEOUT.CONNECT"
        if isinstance(cause, ConnectionRefusedError) or code == "DPY-6005":
            return "CONNECTION_FAILED", "NET.CONNECT_REFUSED"
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "TIMEOUT", "TIMEOUT.CONNECT"
    if isinstance(exc, OSError):
        return "CONNECTION_FAILED", "NET.RESET"
    return "CONNECTION_FAILED", "DB.CONNECTION_FAILED"
