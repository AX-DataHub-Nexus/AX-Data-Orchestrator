"""BFF session (ADR-0015 §3): the API does Google OIDC itself; the browser holds only an HttpOnly cookie.

- Login: GET /auth/login sets a short-lived pre-auth cookie and keeps state, nonce and the PKCE verifier in Valkey under
  that cookie. The callback must present the same cookie (no login CSRF), uses it once (GETDEL), and every login mints
  a new session id (no fixation). Google's tokens are checked once and never stored.
- id_token (review H3): RS256 only, keys only from the provider's JWKS (jku/x5u ignored), iss one of the provider's
  issuers, aud == client id (single value), azp == client id when present, exp/iat with 30 s leeway, iat at most
  10 minutes old, nonce (constant time), email_verified is True. The account is `<provider>:<sub>`; no email linking.
- Session: Valkey key = sha256(sid); value sealed with AES-GCM under HKDF(sid, salt=server secret) (review H2), so
  neither a Valkey dump nor Valkey write access makes a session without the server secret. Valkey down -> fail closed.
- Lifetime (review H5): idle 30 min (TTL extended at most once a minute with SET XX, so a concurrent logout is never
  undone), 10 h hard cap from `created`. Each session is listed in the per-user index bff:user:<h(sub)>; a session
  absent from it is dead, so ending one device, logout-all and account deletion take effect on the next request.
- Providers are code constants (Google). UDCP_OIDC_DEV_ISSUER (a local test issuer) is read only in development;
  check_environment() refuses to start elsewhere when it or other dev values are present (review H4).
- URLs are built from CONSOLE_URL, never from the request Host.
"""
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import time
from base64 import urlsafe_b64encode
from functools import cache
from urllib.parse import urlencode, urlsplit

import httpx
import jwt
import redis
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from . import ratelimit, vault
from .config import APP_ENV, CONSOLE_URL
from .errors import UdcpError

router = APIRouter(prefix="/api/v1/auth")
log = logging.getLogger("udcp.session")
GOOGLE = {"name": "google", "issuers": ("https://accounts.google.com", "accounts.google.com"),
          "authorize": "https://accounts.google.com/o/oauth2/v2/auth", "token": "https://oauth2.googleapis.com/token",
          "jwks": "https://www.googleapis.com/oauth2/v3/certs"}
CALLBACK = f"{CONSOLE_URL}/api/v1/auth/callback"
SECURE = CONSOLE_URL.startswith("https://")
SID_COOKIE = "__Host-udcp_sid" if SECURE else "udcp_sid"  # __Host- needs Secure; dev runs on plain http
LOGIN_COOKIE = "__Host-udcp_login" if SECURE else "udcp_login"
LOGIN_TTL, IDLE, MAX_AGE, TOUCH_EVERY = 600, 1800, 36_000, 60
LOGIN_RATE, LOGIN_RATE_ALL = 30, 3000  # sign-in starts per client IP, and in all, per 10 minutes (bounds Valkey use)
MAX_SESSIONS = 20  # live sessions per person
IAT_MAX_AGE = 600
NO_STORE = {"Cache-Control": "no-store"}
_NEXT = re.compile(r"/(?![/\\])[\x21-\x7e]*")  # one leading slash, no scheme-relative //, no backslash or controls
DEV_SECRET = b"udcp-development-only-session-secret"  # development only; check_environment() refuses it elsewhere


def _dev_issuer() -> str | None:
    return os.environ.get("UDCP_OIDC_DEV_ISSUER") if APP_ENV == "development" else None


def check_environment() -> None:
    """Startup check (review H4): outside development no dev value is visible and every login secret is present."""
    if APP_ENV == "development":
        return
    bad = [n for n in ("UDCP_OIDC_DEV_ISSUER", "DEV_LOGIN_PASSWORD") if os.environ.get(n)]
    bad += [n for n in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "UDCP_SESSION_SECRET_FILE") if not os.environ.get(n)]
    if not CONSOLE_URL.startswith("https://"):
        bad.append("CONSOLE_URL (https)")
    if bad:
        raise RuntimeError(f"identity settings not allowed in {APP_ENV}: {', '.join(bad)}")
    _server_secret()


@cache
def _server_secret() -> bytes:
    """The session sealing secret: a secret file like the KEK (Render: /etc/secrets)."""
    path = os.environ.get("UDCP_SESSION_SECRET_FILE")
    if not path:
        if APP_ENV != "development":
            raise RuntimeError("UDCP_SESSION_SECRET_FILE is required outside development")
        return DEV_SECRET
    v = vault.read_secret_file(path, "UDCP_SESSION_SECRET_FILE").strip()  # same O_NOFOLLOW/mode/owner checks as the KEK
    if len(v) < 32:
        raise RuntimeError("session secret must be at least 32 bytes")
    if APP_ENV != "development" and v == DEV_SECRET:
        raise RuntimeError("session secret is the development value")
    return v


@cache
def _discover(issuer: str) -> dict:
    """Development issuer only: endpoints from discovery, whose `issuer` must equal the configured one."""
    try:
        d = httpx.get(f"{issuer}/.well-known/openid-configuration", timeout=5).json()
    except (httpx.HTTPError, ValueError) as e:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", type(e).__name__) from None
    if d.get("issuer") != issuer:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "discovery issuer mismatch")
    return {"name": "dev", "issuers": (issuer,), "authorize": d["authorization_endpoint"], "token": d["token_endpoint"],
            "jwks": d["jwks_uri"]}


def _provider() -> dict:
    p = _discover(dev) if (dev := _dev_issuer()) else GOOGLE
    cid, secret = os.environ.get("GOOGLE_CLIENT_ID"), os.environ.get("GOOGLE_CLIENT_SECRET")
    if not cid or not secret:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET not set")
    return p | {"client_id": cid, "client_secret": secret}


@cache
def _jwks(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=False, lifespan=300, timeout=5)  # the JWK set is cached 300 s


def safe_next(raw: str | None) -> str:
    return raw if raw and len(raw) <= 300 and "\\" not in raw and _NEXT.fullmatch(raw) else "/app"


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _key(sid: str) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=_server_secret(), info=b"udcp-bff-session v2").derive(sid.encode())


def _meta_key(sub: str) -> bytes:  # device list entries: readable without the sid, never without the server secret
    return HKDF(hashes.SHA256(), 32, salt=_server_secret(), info=b"udcp-bff-device v1").derive(sub.encode())


def _kv():
    # no PING: every polled request would pay a round trip for it. Sessions still fail closed, unlike rate limits:
    # a RedisError from the command itself becomes AUTH.PROVIDER_UNAVAILABLE (main.on_store_error).
    return ratelimit._client()


def _sess(h: str) -> str:
    return f"bff:sess:{h}"


def _user(sub: str) -> str:
    return f"bff:user:{_h(sub)}"


def _block(sub: str) -> str:
    return f"bff:block:{_h(sub)}"


def block(sub: str) -> None:
    """Operator block (review M3): no new session until unblock(), and every current one ends now. No TTL."""
    try:  # the operator CLI calls this outside the API's RedisError handler
        end_all(sub)  # first: deletes still work when the store is full and refuses writes
        _kv().set(_block(sub), "1")
        end_all(sub)  # a sign-in that slipped in between
    except redis.RedisError:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "session store unreachable") from None


def unblock(sub: str) -> bool:
    try:
        return bool(_kv().delete(_block(sub)))
    except redis.RedisError:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "session store unreachable") from None


def _evict_oldest(kv, sub: str, live: list[str]) -> None:
    """At the per-person cap, the oldest session makes room for the new one (shortcut: not atomic; two logins at
    the same instant can leave one extra session until it idles out)."""
    created = {}
    for h, blob in kv.hgetall(_user(sub)).items():
        h = h.decode() if isinstance(h, bytes) else h
        try:
            created[h] = json.loads(vault._open(_meta_key(sub), blob, h.encode()))["created"]
        except Exception:  # noqa: BLE001 -- unreadable entry: evict it first
            created[h] = 0
    for h in sorted((x for x in live if x in created), key=created.get)[:len(live) - MAX_SESSIONS + 1]:
        kv.delete(_sess(h))
        kv.hdel(_user(sub), h)


def _ttl(s: dict, now: float) -> int:
    return int(min(IDLE, s["created"] + MAX_AGE - now))


def _write(kv, sid: str, s: dict, *, new: bool) -> bool:
    """Store the session and its device entry. Refresh (new=False) only overwrites a key that still exists."""
    now, h = time.time(), _h(sid)
    if (ttl := _ttl(s, now)) <= 0:
        return False
    if not kv.set(_sess(h), vault._seal(_key(sid), json.dumps(s).encode(), h.encode()), ex=ttl,
                  nx=new, xx=not new):
        return False
    meta = {k: s[k] for k in ("created", "seen", "ua", "ip")} | {"expires": min(now + IDLE, s["created"] + MAX_AGE)}
    kv.hset(_user(s["sub"]), h, vault._seal(_meta_key(s["sub"]), json.dumps(meta).encode(), h.encode()))
    kv.expire(_user(s["sub"]), MAX_AGE)
    return True


def _prune(kv, sub: str) -> list[str]:
    """Drop index entries whose session expired; -> the live session hashes."""
    hs = [x.decode() if isinstance(x, bytes) else x for x in kv.hkeys(_user(sub))]
    dead = [h for h in hs if not kv.exists(_sess(h))]
    if dead:
        kv.hdel(_user(sub), *dead)
    return [h for h in hs if h not in dead]


def _blacklisted(sub: str, email: str | None) -> bool:
    """The account blacklist (ADR-0018): by id and by verified email, kept in Postgres."""
    from sqlalchemy import text

    from .db import engine
    with engine.connect() as c:
        return bool(c.execute(text("select platform.account_blocked(:s, :e)"), {"s": sub, "e": email}).scalar())


def start(identity: dict, request: Request | None = None) -> str:
    """A new session for a verified identity {sub, email, name?, hd?}. Called only by the verified callback and the
    development router (and test helpers in-process)."""
    if _blacklisted(identity["sub"], identity.get("email")):
        log.warning("login refused: blacklisted subject %s", _h(identity["sub"])[:16])
        raise UdcpError("AUTH.ACCOUNT_BLOCKED", "account blocked for a security policy violation")
    kv, now = _kv(), time.time()
    if kv.exists(_block(identity["sub"])):
        log.warning("login refused: blocked subject %s", _h(identity["sub"])[:16])
        raise UdcpError("PERM.DENIED", "this account is blocked by the operator")
    if len(live := _prune(kv, identity["sub"])) >= MAX_SESSIONS:
        _evict_oldest(kv, identity["sub"], live)
    ua = (request.headers.get("user-agent", "") if request else "")[:300]
    ip = request.client.host if request and request.client else None
    s = {"sub": identity["sub"], "email": identity.get("email"), "name": identity.get("name"), "hd": identity.get("hd"),
         "email_verified": identity.get("email_verified") is True, "created": now, "seen": now, "ua": ua, "ip": ip}
    sid = secrets.token_urlsafe(32)
    try:
        _write(kv, sid, s, new=True)
    except redis.RedisError:  # e.g. OOM under noeviction: refuse the login, never 500
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "session store refused the write") from None
    log.info("session started subject=%s", _h(identity["sub"])[:16])
    return sid


def _load(kv, sid: str) -> dict | None:
    h = _h(sid)
    blob = kv.get(_sess(h))
    if blob is None:
        return None
    try:
        s = json.loads(vault._open(_key(sid), blob, h.encode()))
    except Exception:  # noqa: BLE001 -- tampered or foreign blob: treat as no session
        return None
    now = time.time()
    if now > s["created"] + MAX_AGE or now - s["seen"] > IDLE or not kv.hexists(_user(s["sub"]), h):
        kv.delete(_sess(h))  # ended elsewhere (device list, logout-all, account deletion) or past its lifetime
        return None
    return s


def current(request: Request) -> dict | None:
    """The signed-in session for this request, or None. Extends the idle timer at most once a minute."""
    sid = request.cookies.get(SID_COOKIE)
    if not sid:
        return None
    kv = _kv()
    s = _load(kv, sid)
    if s is None:
        return None
    stale = time.time() - s["seen"] >= TOUCH_EVERY
    # A block normally ends every session at once. This catches what that missed (the store was down, or another account
    # with the same address was blocked) within a minute, without a query on every request.
    if stale and _blacklisted(s["sub"], s.get("email")):
        kv.delete(_sess(_h(sid)))
        log.warning("session ended: blacklisted subject %s", _h(s["sub"])[:16])
        return None
    if stale and request.headers.get("x-poll") != "1":  # polls never extend (H5)
        s = s | {"seen": time.time()}
        try:
            if not _write(kv, sid, s, new=False):
                return None  # logged out between our read and this write: stay logged out
        except redis.RedisError:
            pass  # could not extend; the session still holds until its current TTL
    return s


def end(sub: str, h: str) -> bool:
    """End one of the caller's own sessions by its public id (sha256 of the sid). False if it is not theirs."""
    kv = _kv()
    if not kv.hexists(_user(sub), h):  # only the caller's own index: no ending another person's session (IDOR)
        return False
    kv.delete(_sess(h))
    kv.hdel(_user(sub), h)
    log.info("session revoked subject=%s", _h(sub)[:16])
    return True


def end_all(sub: str) -> None:
    """Every session of this person ends now (logout everywhere, account deletion, an operator's block)."""
    kv = _kv()
    for h in kv.hkeys(_user(sub)):
        kv.delete(_sess(h.decode() if isinstance(h, bytes) else h))
    kv.delete(_user(sub))
    log.info("all sessions revoked subject=%s", _h(sub)[:16])


def devices(sub: str, current_sid: str | None) -> list[dict]:
    kv, out = _kv(), []
    mine = _h(current_sid) if current_sid else None
    live = set(_prune(kv, sub))
    for h, blob in kv.hgetall(_user(sub)).items():
        h = h.decode() if isinstance(h, bytes) else h
        if h not in live:
            continue
        try:
            out.append({"id": h, "current": h == mine} | json.loads(vault._open(_meta_key(sub), blob, h.encode())))
        except Exception:  # noqa: BLE001 -- a foreign entry is not shown
            continue
    return out


def _set_sid(resp: Response, sid: str) -> None:
    resp.set_cookie(SID_COOKIE, sid, max_age=MAX_AGE, path="/", secure=SECURE, httponly=True, samesite="lax")


def _drop(request: Request, resp: Response) -> None:
    """End the request's session on the server, then clear the cookie. A store failure raises (review M-1): the
    cookie stays so the user can retry, instead of a logout that only looks done."""
    if old := request.cookies.get(SID_COOKIE):
        kv = _kv()
        if s := _load(kv, old):
            kv.hdel(_user(s["sub"]), _h(old))
        kv.delete(_sess(_h(old)))
    resp.delete_cookie(SID_COOKIE, path="/", secure=SECURE, httponly=True, samesite="lax")


def _exchange(p: dict, code: str, verifier: str) -> str:
    try:
        r = httpx.post(p["token"], data={"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
                                         "code_verifier": verifier, "client_id": p["client_id"],
                                         "client_secret": p["client_secret"]}, timeout=5)
    except httpx.HTTPError as e:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", type(e).__name__) from None
    if r.status_code in (400, 401):
        raise UdcpError("AUTH.UNAUTHENTICATED", "token endpoint refused")
    if r.status_code >= 300:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", f"token endpoint {r.status_code}")
    try:
        return str(r.json()["id_token"])
    except (ValueError, KeyError, TypeError):
        raise UdcpError("AUTH.UNAUTHENTICATED", "no id token") from None


def verify_id_token(p: dict, idt: str, nonce: str) -> dict:
    """-> the identity {sub, email, name, hd}. Every check listed in the module docstring (review H3)."""
    try:
        key = _jwks(p["jwks"]).get_signing_key_from_jwt(idt).key
    except jwt.PyJWKClientConnectionError:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "jwks") from None
    except jwt.PyJWTError:
        raise UdcpError("AUTH.UNAUTHENTICATED", "id token key") from None
    try:
        c = jwt.decode(idt, key, algorithms=["RS256"], audience=p["client_id"], issuer=list(p["issuers"]), leeway=30,
                       options={"require": ["iss", "aud", "sub", "exp", "iat", "nonce"]})
    except jwt.PyJWTError:
        raise UdcpError("AUTH.UNAUTHENTICATED", "id token") from None
    if c["aud"] != p["client_id"] or c.get("azp", p["client_id"]) != p["client_id"]:
        raise UdcpError("AUTH.UNAUTHENTICATED", "audience")
    if time.time() - float(c["iat"]) > IAT_MAX_AGE:
        raise UdcpError("AUTH.UNAUTHENTICATED", "id token too old")
    if not hmac.compare_digest(str(c["nonce"]).encode(), nonce.encode()):
        raise UdcpError("AUTH.UNAUTHENTICATED", "nonce")
    if c.get("email_verified") is not True:
        raise UdcpError("PERM.DENIED", "email not verified")
    hd = c.get("hd")
    return {"sub": f"{p['name']}:{c['sub']}", "email": c.get("email"), "name": c.get("name"),
            "hd": hd if isinstance(hd, str) else None, "email_verified": True}


def _client_net(request: Request) -> str:
    """The rate-limit identity of a client (ratelimit.net)."""
    return ratelimit.net(request.client.host if request.client else "-")


def _csrf_ok(request: Request) -> bool:
    return request.headers.get("x-csrf") == "1" and request.headers.get("sec-fetch-site") in (None, "same-origin")


# ---- routes (public: they create or end the session) ---------------------------------------------------------------

@router.get("/login")
def login(request: Request, next: str | None = None):  # noqa: A002 -- the console's name
    # unauthenticated and it writes to Valkey: bound per client IP (X-Client-IP behind the origin lock)
    if not ratelimit.take("ip", f"login:{_client_net(request)}", LOGIN_RATE, 600) \
            or not ratelimit.take("ip", "login:all", LOGIN_RATE_ALL, 600):
        raise UdcpError("RATE.LIMITED", "too many sign-in attempts")
    p = _provider()
    state, nonce, verifier, pre = (secrets.token_urlsafe(32) for _ in range(4))
    challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    try:
        _kv().set(f"bff:login:{_h(pre)}", json.dumps({"state": state, "nonce": nonce, "verifier": verifier,
                                                       "next": safe_next(next)}), ex=LOGIN_TTL)
    except redis.RedisError:  # OOM under noeviction: fail closed with a known code
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "session store refused the write") from None
    q = {"client_id": p["client_id"], "response_type": "code", "scope": "openid email profile",
         "redirect_uri": CALLBACK, "state": state, "nonce": nonce, "code_challenge": challenge,
         "code_challenge_method": "S256"}
    resp = RedirectResponse(f"{p['authorize']}?{urlencode(q)}", 302, headers=NO_STORE)
    resp.set_cookie(LOGIN_COOKIE, pre, max_age=LOGIN_TTL, path="/", secure=SECURE, httponly=True, samesite="lax")
    return resp


@router.get("/callback")
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    pre, kv = request.cookies.get(LOGIN_COOKIE), _kv()
    raw = kv.getdel(f"bff:login:{_h(pre)}") if pre else None
    pending = json.loads(raw) if raw else None
    if error or not code or not pending or not state \
            or not hmac.compare_digest(state.encode(), pending["state"].encode()):
        # cancelled, planted or stale callback. The current session is left alone: a cross-site link to this URL
        # must not sign anyone out (review M-2; /logout needs the CSRF header)
        log.info("login callback refused (no matching pending login)")
        resp = RedirectResponse(f"{CONSOLE_URL}/", 302, headers=NO_STORE)
    else:
        p = _provider()
        try:
            identity = verify_id_token(p, _exchange(p, code, pending["verifier"]), pending["nonce"])
        except UdcpError as e:
            log.warning("login failed: %s", e.code)
            raise
        resp = RedirectResponse(f"{CONSOLE_URL}{safe_next(pending['next'])}", 302, headers=NO_STORE)
        _drop(request, resp)
        try:
            _set_sid(resp, start(identity, request))
        except UdcpError as e:
            if e.code != "AUTH.ACCOUNT_BLOCKED":
                raise
            resp = RedirectResponse(f"{CONSOLE_URL}/login?blocked=1", 302, headers=NO_STORE)  # the page says why
    resp.delete_cookie(LOGIN_COOKIE, path="/", secure=SECURE, httponly=True, samesite="lax")
    return resp


@router.get("/session")
def session(request: Request):
    """Who is signed in, for the console. 200 either way: a signed-out visitor is not an error."""
    s = current(request)
    if s is None:
        return JSONResponse({"authenticated": False}, headers=NO_STORE)
    return JSONResponse({"authenticated": True, "sub": s["sub"], "email": s["email"], "name": s.get("name")},
                        headers=NO_STORE)


@router.post("/logout", status_code=204)
def logout(request: Request):
    if not _csrf_ok(request):
        raise UdcpError("PERM.DENIED", "missing CSRF header")
    resp = Response(status_code=204, headers=NO_STORE)
    _drop(request, resp)
    return resp


# Development only (main.py registers it when APP_ENV=development and Google is not configured): sign in as
# dev@nexus.local without Google, on loopback only.
DEV_EMAIL, DEV_SUB = "dev@nexus.local", "dev:local"
dev_router = APIRouter(prefix="/api/v1/auth")


@dev_router.post("/dev-login", status_code=204)
def dev_login(request: Request):
    if APP_ENV != "development":
        raise UdcpError("VAL.NOT_FOUND", "dev login is off")
    if os.environ.get("GOOGLE_CLIENT_ID") and os.environ.get("GOOGLE_CLIENT_SECRET"):
        raise UdcpError("VAL.NOT_FOUND", "Google is configured: the console uses the real sign-in")  # 404 -> /auth/login
    if not _csrf_ok(request):
        raise UdcpError("PERM.DENIED", "missing CSRF header")
    # a development build put on a public host must not hand out the dev account
    if urlsplit(os.environ.get("CONSOLE_URL", "")).hostname not in ("localhost", "127.0.0.1") \
            or (request.client and request.client.host not in ("127.0.0.1", "::1", "localhost", "testclient")):
        raise UdcpError("VAL.NOT_FOUND", "dev login is local only")
    resp = Response(status_code=204, headers=NO_STORE)
    _drop(request, resp)
    _set_sid(resp, start({"sub": DEV_SUB, "email": DEV_EMAIL, "name": "Dev", "email_verified": True}, request))
    return resp
