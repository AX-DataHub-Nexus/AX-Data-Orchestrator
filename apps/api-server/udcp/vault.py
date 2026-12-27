"""Secrets Vault: envelope encryption for connection secrets (docs/security/security-architecture.md §3).

- Every secret version gets its own 256-bit DEK; the secret is sealed with AES-256-GCM under the DEK, and the DEK is
  sealed under the environment KEK. Only ciphertext, the wrapped DEK and the KEK id reach the database.
- AAD binds both to tenant:connection:environment:version, so a row copied to another tenant, connection,
  environment or version fails to decrypt.
- Each process loads only its own APP_ENV keyring (UDCP_VAULT_KEYS_<ENV> = "kid:base64key[,kid:base64key...]",
  first = current). A development server therefore cannot open production secrets, and vice versa.
- Production wraps DEKs with a Transit engine instead (OpenBao or HashiCorp Vault, same HTTP API): UDCP_TRANSIT_ADDR,
  UDCP_TRANSIT_TOKEN, UDCP_TRANSIT_KEY. The KEK never leaves the Transit server; kek_id is "transit:<key>", and the AAD
  goes along as Transit associated_data so the binding above still holds.
"""
import base64
import json
import os
import time
from dataclasses import dataclass
from functools import cache

import httpx
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import APP_ENV, ENVIRONMENTS

NONCE = 12


class VaultError(Exception):
    """Decryption or keyring failure. Never carries key material or plaintext."""


@dataclass(frozen=True)
class Sealed:
    kek_id: str
    wrapped_dek: bytes  # nonce || AESGCM(kek).encrypt(dek)
    ciphertext: bytes   # nonce || AESGCM(dek).encrypt(secret)


def _transit() -> dict | None:
    addr = os.environ.get("UDCP_TRANSIT_ADDR", "").rstrip("/")
    if not addr:
        return None
    host = httpx.URL(addr).host
    if not addr.startswith("https://") and host not in ("127.0.0.1", "localhost", "::1"):
        raise VaultError("UDCP_TRANSIT_ADDR must be https (plain http only on loopback)")
    token, key = os.environ.get("UDCP_TRANSIT_TOKEN"), os.environ.get("UDCP_TRANSIT_KEY")
    if not token or not key:
        raise VaultError("UDCP_TRANSIT_TOKEN and UDCP_TRANSIT_KEY are required with UDCP_TRANSIT_ADDR")
    return {"addr": addr, "token": token, "key": key, "mount": os.environ.get("UDCP_TRANSIT_MOUNT", "transit")}


def _transit_call(t: dict, op: str, key: str, body: dict) -> dict:
    try:
        r = httpx.post(f"{t['addr']}/v1/{t['mount']}/{op}/{key}", json=body, headers={"X-Vault-Token": t["token"]},
                       timeout=5)
        r.raise_for_status()
        return r.json()["data"]
    except (httpx.HTTPError, ValueError, KeyError):
        raise VaultError(f"transit {op} failed") from None  # no body: it could echo input


_renewed = [0.0]


def transit_ok() -> float | None:
    """For the worker's metrics: 1 = OpenBao unsealed and our periodic token renewed within the hour, 0 = not (the
    alert fires), None = Transit not in use (development keyring). Renewing here keeps the 768h token alive."""
    try:
        t = _transit()
        if t is None:
            return None
        if time.monotonic() - _renewed[0] > 3600 or not _renewed[0]:
            httpx.post(f"{t['addr']}/v1/auth/token/renew-self", headers={"X-Vault-Token": t["token"]},
                       timeout=5).raise_for_status()
            _renewed[0] = time.monotonic()
        return 0.0 if httpx.get(f"{t['addr']}/v1/sys/seal-status", timeout=5).json()["sealed"] else 1.0
    except (VaultError, httpx.HTTPError, ValueError, KeyError):
        return 0.0


def _wrap(dek: bytes, ad: bytes, env: str) -> tuple[str, bytes]:
    if t := _transit():
        d = _transit_call(t, "encrypt", t["key"], {"plaintext": base64.b64encode(dek).decode(),
                                                    "associated_data": base64.b64encode(ad).decode()})
        return f"transit:{t['key']}", d["ciphertext"].encode()
    kid, kek = keyring(env)[0]
    return kid, _seal(kek, dek, ad)


def _unwrap(s: "Sealed", ad: bytes, env: str) -> bytes:
    if s.kek_id.startswith("transit:"):
        t = _transit()
        if t is None:
            raise VaultError("secret is wrapped by Transit but UDCP_TRANSIT_ADDR is not set")
        d = _transit_call(t, "decrypt", s.kek_id.removeprefix("transit:"),
                          {"ciphertext": bytes(s.wrapped_dek).decode(), "associated_data": base64.b64encode(ad).decode()})
        return base64.b64decode(d["plaintext"])
    return _open(_kek(s.kek_id, env), s.wrapped_dek, ad)


@cache
def keyring(env: str = APP_ENV) -> tuple[tuple[str, bytes], ...]:
    if env == "production":
        raise VaultError("production KEK must come from KMS/OpenBao Transit (UDCP_TRANSIT_ADDR), not an environment variable")
    raw = os.environ.get(f"UDCP_VAULT_KEYS_{env.upper()}", "")
    keys = []
    for item in filter(None, (p.strip() for p in raw.split(","))):
        kid, _, b64 = item.partition(":")
        key = base64.b64decode(b64, validate=True)
        if not kid or len(key) != 32:
            raise VaultError(f"keyring entry {kid or '?'} is not a 256-bit key")
        keys.append((kid, key))
    if not keys:
        raise VaultError(f"UDCP_VAULT_KEYS_{env.upper()} is not set")
    return tuple(keys)


def check_environment(env: str = APP_ENV) -> None:
    """Startup check: this process's keyring loads, and no other environment's keyring is visible to it.
    A process that can read another environment's KEK could open that environment's secrets."""
    foreign = [e for e in ENVIRONMENTS if e != env and os.environ.get(f"UDCP_VAULT_KEYS_{e.upper()}")]
    if foreign:
        raise VaultError(f"{env} process must not see the keyring of: {', '.join(foreign)}")
    if _transit():
        return
    keyring(env)


def _kek(kid: str, env: str) -> bytes:
    for k, key in keyring(env):
        if k == kid:
            return key
    raise VaultError("KEK not in this environment's keyring")


def aad(tenant_id, connection_id, version: int, env: str = APP_ENV) -> bytes:
    return f"{tenant_id}:{connection_id}:{env}:{version}".encode()


def _seal(key: bytes, data: bytes, ad: bytes) -> bytes:
    n = os.urandom(NONCE)
    return n + AESGCM(key).encrypt(n, data, ad)


def _open(key: bytes, blob: bytes, ad: bytes) -> bytes:
    try:
        return AESGCM(key).decrypt(blob[:NONCE], blob[NONCE:], ad)
    except Exception:
        raise VaultError("decryption failed (wrong key, tenant, connection, environment or version)") from None


def seal(secret: dict, ad: bytes, env: str = APP_ENV) -> Sealed:
    dek = AESGCM.generate_key(bit_length=256)
    kid, wrapped = _wrap(dek, ad, env)
    return Sealed(kid, wrapped, _seal(dek, json.dumps(secret).encode(), ad))


def unseal(s: Sealed, ad: bytes, env: str = APP_ENV) -> dict:
    return json.loads(_open(_unwrap(s, ad, env), s.ciphertext, ad))


def rewrap(s: Sealed, ad: bytes, env: str = APP_ENV) -> Sealed:
    """KEK rotation (or keyring -> Transit migration): re-seal only the DEK under the current KEK; the secret
    ciphertext is untouched."""
    kid, wrapped = _wrap(_unwrap(s, ad, env), ad, env)
    return Sealed(kid, wrapped, s.ciphertext)


def hint(secret: dict) -> str | None:
    """Masked display. Last 4 characters only for values of 32+ characters (review L1), else dots."""
    values = [v for k, v in secret.items() if k not in ("username", "ssh_key") and isinstance(v, str)]
    if not values:
        return None
    v = values[0]
    return "••••" + v[-4:] if len(v) >= 32 else "••••••••"
