"""Platform object store (RAW and dataset files) on the local S3-compatible service (SeaweedFS; S3 in production).

This is our own storage, not a tenant destination, so it is reached directly rather than through egress.
Keys always start with the tenant id: `raw/<tenant>/...` holds source responses byte for byte, `data/<tenant>/...`
holds parsed records. Nothing is overwritten: a write to an existing key fails (RAW is immutable).
"""
import hashlib
import os
from urllib.parse import quote

import httpx

from .errors import UdcpError
from .s3probe import sign

TIMEOUT = httpx.Timeout(30.0, connect=5.0)


def _base() -> tuple[str, str, str, str]:
    e = os.environ
    endpoint = e.get("S3_ENDPOINT") or f"http://127.0.0.1:{e.get('S3_PORT', '18333')}"
    return endpoint.rstrip("/"), e["S3_BUCKET_RAW"], e["S3_ACCESS_KEY"], e["S3_SECRET_KEY"]


def _url(key: str) -> str:
    endpoint, bucket, *_ = _base()
    return f"{endpoint}/{bucket}/{quote(key, safe='/-_.~')}"


def _call(method: str, key: str, body: bytes = b"") -> httpx.Response:
    *_, access, secret = _base()
    url = _url(key)
    headers = sign(method, url, os.environ.get("S3_REGION", "us-east-1"), access, secret,
                   payload_sha256=hashlib.sha256(body).hexdigest())
    try:
        return httpx.request(method, url, headers=headers, content=body or None, timeout=TIMEOUT, trust_env=False)
    except httpx.HTTPError as e:
        raise UdcpError("STORAGE.UNAVAILABLE", type(e).__name__) from None


def put(key: str, body: bytes) -> str:
    """Write once. shortcut: exists-check then PUT is not atomic; keys carry a fresh version uuid so two writers
    never pick the same key. Switch to If-None-Match / object lock when the store supports it."""
    if _call("HEAD", key).status_code == 200:
        raise UdcpError("CONFLICT.ALREADY_EXISTS", "object exists")
    r = _call("PUT", key, body)
    if r.status_code != 200:
        raise UdcpError("STORAGE.UNAVAILABLE", f"put {r.status_code}")
    return key


def delete(key: str) -> None:
    """Idempotent: a missing object counts as deleted (purges are retried)."""
    r = _call("DELETE", key)
    if r.status_code not in (200, 204, 404):
        raise UdcpError("STORAGE.UNAVAILABLE", f"delete {r.status_code}")


def get(key: str) -> bytes:
    r = _call("GET", key)
    if r.status_code == 404:
        raise UdcpError("VAL.NOT_FOUND", "object not found")
    if r.status_code != 200:
        raise UdcpError("STORAGE.UNAVAILABLE", f"get {r.status_code}")
    return r.content
