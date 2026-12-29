"""Ops signals for the Grafana alert rules (ADR-0012 §5), pushed as OTLP/HTTP JSON to the collector.

The API pushes its request and 5xx counters; the worker pushes a heartbeat, the backup and restore-check ages,
disk and memory headroom, and the TLS certificate expiry of UDCP_PUBLIC_HOST. Pushing is opt-in: it runs only
when UDCP_OTLP_URL is set (tests set it empty; production on Render leaves it empty, ADR-0016 §7). A push that fails
is dropped: alerts see the gap, nothing blocks. A push never reads Postgres: a read every PUSH_EVERY would keep Neon
from its 5-minute idle sleep and spend its 100 CU-hours, so free-tier gauges are the values this process cached.
"""
import logging
import os
import shutil
import socket
import ssl
import threading
import time

import httpx

log = logging.getLogger("udcp.metrics")
# 300 s in production: at 30 s two processes would push ~350 MB a month out of the 1 GB free egress (ADR-0015 §5)
PUSH_EVERY = 300 if os.environ.get("APP_ENV") == "production" else 30
_start, _lock, _http = time.time_ns(), threading.Lock(), {"requests": 0, "errors": 0}
beat = {"t": 0.0}  # set by the worker's sweeper after each round: a stuck sweeper stops the heartbeat
sweep_errors = {"n": 0}  # sweep tasks that raised (worker.sweep, prune_tables): retention or expiry silently stopping


def count(status: int) -> None:
    with _lock:
        _http["requests"] += 1
        _http["errors"] += status >= 500


def _gauge(name: str, value: float) -> dict:
    return {"name": name, "gauge": {"dataPoints": [{"asDouble": float(value), "timeUnixNano": str(time.time_ns())}]}}


def _sum(name: str, value: int) -> dict:
    return {"name": name, "sum": {"aggregationTemporality": 2, "isMonotonic": True, "dataPoints": [
        {"asInt": str(value), "startTimeUnixNano": str(_start), "timeUnixNano": str(time.time_ns())}]}}


def api() -> list[dict]:
    with _lock:
        return [_sum("udcp_http_requests", _http["requests"]), _sum("udcp_http_errors", _http["errors"])]


def _cert_expiry(host: str) -> float:
    """notAfter of the certificate the host serves. Not verified on purpose: an expired or broken certificate must
    still report a time (in the past), or the alert would see no data and stay quiet."""
    from cryptography import x509
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    with socket.create_connection((host, 443), timeout=5) as raw, ctx.wrap_socket(raw, server_hostname=host) as s:
        return x509.load_der_x509_certificate(s.getpeercert(binary_form=True)).not_valid_after_utc.timestamp()


def worker() -> list[dict]:
    from .ratelimit import _client  # the same Valkey the API uses
    from .vault import kek_ok
    out = [_gauge("udcp_worker_last_seen", beat["t"])] if time.time() - beat["t"] < 120 else []
    out.append(_sum("udcp_sweep_errors", sweep_errors["n"]))
    out.append(_gauge("udcp_kek_ok", kek_ok()))
    disk = shutil.disk_usage("/")
    out.append(_gauge("udcp_disk_free_ratio", disk.free / disk.total))
    mem = dict(line.split(":", 1) for line in open("/proc/meminfo"))
    out.append(_gauge("udcp_memory_available_ratio", int(mem["MemAvailable"].split()[0]) / int(mem["MemTotal"].split()[0])))
    try:
        for key, name in (("udcp:backup:last_ok", "udcp_backup_last_ok"), ("udcp:backup:restore_ok", "udcp_restore_check_last_ok")):
            if v := _client().get(key):
                out.append(_gauge(name, float(v)))
    except Exception as e:  # Valkey down: the backup gauges go missing and their alerts fire
        log.warning("backup marks unreadable: %s", type(e).__name__)
    from . import freetier  # free-plan usage vs cap per counter (ADR-0015 §8), for the "near the cap" alert
    if freetier.on():
        for name, (used, cap) in freetier.cached_usage().items():
            out.append(_gauge(f"udcp_free_{name}_ratio", used / cap))
    if host := os.environ.get("UDCP_PUBLIC_HOST"):
        try:
            out.append(_gauge("udcp_tls_cert_expiry", _cert_expiry(host)))
        except (OSError, ssl.SSLError) as e:
            log.warning("certificate check failed: %s", type(e).__name__)
    return out


def push(service: str, metrics: list[dict]) -> None:
    body = {"resourceMetrics": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": service}}]},
                                 "scopeMetrics": [{"scope": {"name": "udcp"}, "metrics": metrics}]}]}
    from .errors import UdcpError
    try:  # an outside collector's bytes are charged by freetier.install(); at the egress cap the push is refused
        httpx.post(os.environ["UDCP_OTLP_URL"].rstrip("/") + "/v1/metrics", json=body, timeout=5, trust_env=False).raise_for_status()
    except httpx.HTTPError as e:
        log.warning("metrics push failed: %s", type(e).__name__)
    except UdcpError as e:
        log.warning("metrics push skipped: %s", e.code)


def start(service: str, collect) -> None:
    if not os.environ.get("UDCP_OTLP_URL"):
        return

    def loop() -> None:
        while True:
            try:
                push(service, collect())
            except Exception:  # a broken collector must never take the API or the worker down
                log.exception("metrics collect failed")
            time.sleep(PUSH_EVERY)
    threading.Thread(target=loop, daemon=True, name="metrics").start()
