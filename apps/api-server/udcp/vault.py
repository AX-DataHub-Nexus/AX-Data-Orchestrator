"""Secrets Vault: envelope encryption for connection secrets (docs/security/security-architecture.md §3).

- Every secret version gets its own 256-bit DEK; the secret is sealed with AES-256-GCM under the DEK, and the DEK is
  sealed under the environment KEK. Only ciphertext, the wrapped DEK and the KEK id reach the database.
- AAD binds both to tenant:connection:environment:version, so a row copied to another tenant, connection,
  environment or version fails to decrypt.
- Each process loads only its own APP_ENV keyring (UDCP_VAULT_KEYS_<ENV> = "kid:base64key[,kid:base64key...]",
  first = current). A development server therefore cannot open production secrets, and vice versa.
- Production reads the same keyring format from a file only (UDCP_KEK_FILE, default /etc/secrets/udcp_kek): a Render
  secret file (ADR-0016 §6), never an environment variable. The KEK sits in process memory in plain.
"""
import base64
import json
import os
import stat
from dataclasses import dataclass
from functools import cache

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


def _wrap(dek: bytes, ad: bytes, env: str) -> tuple[str, bytes]:
    kid, kek = keyring(env)[0]
    return kid, _seal(kek, dek, ad)


def _unwrap(s: "Sealed", ad: bytes, env: str) -> bytes:
    return _open(_kek(s.kek_id, env), s.wrapped_dek, ad)


KEK_FILE = "/etc/secrets/udcp_kek"


def _raw_keyring(env: str) -> str:
    if env != "production":
        return os.environ.get(f"UDCP_VAULT_KEYS_{env.upper()}", "")
    if os.environ.get("UDCP_VAULT_KEYS_PRODUCTION"):
        raise VaultError("production KEK must come from UDCP_KEK_FILE (a secret file), not an environment variable")
    try:
        return read_secret_file(os.environ.get("UDCP_KEK_FILE", KEK_FILE), "UDCP_KEK_FILE").decode()
    except UnicodeDecodeError:
        raise VaultError("UDCP_KEK_FILE is not a readable text keyring") from None


RENDER_SECRETS = "/etc/secrets/"


def _render_path(path: str) -> str | None:
    """ADR-0016 §6: Render secret files. Only in production with UDCP_SECRET_SOURCE=render, and only for a path whose
    real location is under RENDER_SECRETS (a symlink is followed only if it stays inside). Else None."""
    if APP_ENV != "production" or os.environ.get("UDCP_SECRET_SOURCE") != "render":
        return None
    real = os.path.realpath(path)
    inside = all(p.startswith(RENDER_SECRETS) for p in (os.path.abspath(path), real))
    return real if inside else None


def read_secret_file(path: str, name: str) -> bytes:
    """A secret file: a regular file, not a symlink, 0400-like, owned by this
    process's user. Render secret files (_render_path) may instead be group-readable and owned by another user, but
    never group-writable or open to others. Errors name the setting, never the content."""
    render = _render_path(path)
    try:
        fd = os.open(render or path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        raise VaultError(f"{name} is missing or unreadable") from None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise VaultError(f"{name} must be a regular file")
        if render:
            if st.st_mode & 0o027:
                raise VaultError(f"{name} must not be writable by group or open to others (mode 0440 or stricter)")
        else:
            if st.st_mode & 0o077:
                raise VaultError(f"{name} must not be readable by group or others (mode 0400)")
            if st.st_uid != os.geteuid():
                raise VaultError(f"{name} must be owned by this process's user")
        try:
            return f.read()
        except OSError:
            raise VaultError(f"{name} is unreadable") from None


@cache
def keyring(env: str = APP_ENV) -> tuple[tuple[str, bytes], ...]:
    keys = []
    for i, item in enumerate(filter(None, (p.strip() for p in _raw_keyring(env).split(",")))):
        kid, _, b64 = item.partition(":")
        try:
            key = base64.b64decode(b64, validate=True)
        except ValueError:
            key = b""
        if not kid or len(key) != 32:
            raise VaultError(f"keyring entry #{i + 1} is not a kid:base64 256-bit key")  # never echo the entry: it may be key bytes
        if env == "production" and kid.startswith("dev-"):  # bootstrap-env.sh names development keys dev-*
            raise VaultError("production keyring holds a development key")
        keys.append((kid, key))
    if not keys:
        raise VaultError(f"{'UDCP_KEK_FILE' if env == 'production' else f'UDCP_VAULT_KEYS_{env.upper()}'} is not set")
    return tuple(keys)


def kek_ok() -> float:
    """For the worker's metrics (udcp_kek_ok): 1 = this process's keyring loaded, 0 = it did not (the alert fires)."""
    try:
        keyring()
        return 1.0
    except VaultError:
        return 0.0


def check_environment(env: str = APP_ENV) -> None:
    """Startup check: this process's keyring loads, and no other environment's keyring is visible to it.
    A process that can read another environment's KEK could open that environment's secrets."""
    foreign = [e for e in ENVIRONMENTS if e != env and os.environ.get(f"UDCP_VAULT_KEYS_{e.upper()}")]
    if foreign:
        raise VaultError(f"{env} process must not see the keyring of: {', '.join(foreign)}")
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
    """KEK rotation: re-seal only the DEK under the current KEK; the secret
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
