"""BFF session (ADR-0010): the browser holds only an HttpOnly cookie; tokens stay on the server.

- Login: GET /auth/login sets a short-lived pre-auth cookie and keeps state, nonce and the PKCE verifier in Valkey under
  that cookie. The callback must present the same cookie, so a code minted for another account cannot be planted on a
  victim (login CSRF). Every login mints a new session id (no fixation).
- Session: Valkey key = sha256(sid); value sealed with AES-GCM under a key derived from the sid itself (HKDF), so a
  Valkey dump is useless without the cookie and there is no extra secret to rotate. Valkey down -> fail closed.
- Refresh: when the access token has < REFRESH_AT seconds left, one request refreshes under a short lock; the others
  keep using the still-valid token. Refresh tokens are single-use (realm), so a failed refresh ends the session.
- Logout: server-side end of the Keycloak session (client credentials + refresh token), then the local session.
  Backchannel logout from Keycloak (account console, admin) removes the matching local sessions at once.
- URLs are built from CONSOLE_URL, never from the request Host.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from base64 import urlsafe_b64encode
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from . import ratelimit, vault
from .config import APP_ENV, CONSOLE_URL, OIDC_ISSUER
from .errors import UdcpError

router = APIRouter(prefix="/api/v1/auth")
CLIENT_ID = "udcp-bff"
OIDC = f"{OIDC_ISSUER}/protocol/openid-connect"
CALLBACK = f"{CONSOLE_URL}/api/v1/auth/callback"
SECURE = CONSOLE_URL.startswith("https://")
SID_COOKIE = "__Host-udcp_sid" if SECURE else "udcp_sid"  # __Host- needs Secure; dev runs on plain http
LOGIN_COOKIE = "__Host-udcp_login" if SECURE else "udcp_login"
LOGIN_TTL, REFRESH_AT, LOCK_TTL, MAX_AGE = 600, 60, 10, 36_000  # MAX_AGE: 10 h hard cap even if Keycloak misbehaves
LOGIN_RATE = 30  # sign-in starts per client IP per 10 minutes
NO_STORE = {"Cache-Control": "no-store"}
_NEXT = re.compile(r"^/(?![/\\])[\x21-\x7e]*$")  # one leading slash, no scheme-relative //, no backslash or controls
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"


def _secret(client: str) -> str:
    name = "KEYCLOAK_BFF_CLIENT_SECRET" if client == CLIENT_ID else "KEYCLOAK_DEV_TEST_CLIENT_SECRET"
    if not (v := os.environ.get(name)):
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", f"{name} not set")
    return v


def safe_next(raw: str | None) -> str:
    return raw if raw and len(raw) <= 300 and "\\" not in raw and _NEXT.match(raw) else "/app"


def _h(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _key(sid: str) -> bytes:
    return HKDF(hashes.SHA256(), 32, salt=b"udcp-bff-session", info=b"v1").derive(sid.encode())


def _kv():
    try:
        c = ratelimit._client()
        c.ping()
        return c
    except Exception:  # noqa: BLE001 -- sessions fail closed, unlike rate limits
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", "session store unreachable") from None


def _save(kv, sid: str, s: dict) -> None:
    ttl = max(1, min(int(s["refresh_exp"] - time.time()), int(s["created"] + MAX_AGE - time.time())))
    kv.set(f"bff:sess:{_h(sid)}", vault._seal(_key(sid), json.dumps(s).encode(), _h(sid).encode()), ex=ttl)
    if s.get("kcsid"):  # backchannel logout names Keycloak's session id; map it back to ours
        kv.sadd(f"bff:kc:{s['kcsid']}", _h(sid))
        kv.expire(f"bff:kc:{s['kcsid']}", MAX_AGE)


def _load(kv, sid: str) -> dict | None:
    blob = kv.get(f"bff:sess:{_h(sid)}")
    if blob is None:
        return None
    try:
        return json.loads(vault._open(_key(sid), blob, _h(sid).encode()))
    except Exception:  # noqa: BLE001 -- tampered or foreign blob: treat as no session
        return None


def _token(form: dict, client: str) -> dict:
    try:
        r = httpx.post(f"{OIDC}/token", data=form | {"client_id": client, "client_secret": _secret(client)}, timeout=5)
    except httpx.HTTPError as e:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", type(e).__name__) from None
    if r.status_code in (400, 401):
        raise UdcpError("AUTH.UNAUTHENTICATED", "token endpoint refused")
    if r.status_code >= 300:
        raise UdcpError("AUTH.PROVIDER_UNAVAILABLE", f"token endpoint {r.status_code}")
    return r.json()


def _session_from(t: dict, client: str, profile: dict, kcsid: str | None, created: float | None = None) -> dict:
    now = time.time()
    return {"access": t["access_token"], "refresh": t.get("refresh_token"),
            "exp": now + int(t["expires_in"]), "refresh_exp": now + int(t.get("refresh_expires_in") or t["expires_in"]),
            "client": client, "kcsid": kcsid, "created": created or now, "profile": profile}


def _start(t: dict, client: str) -> str:
    from .auth import verify_access  # local: auth imports this module for the cookie path
    c = verify_access(t["access_token"])
    sid = secrets.token_urlsafe(32)
    _save(_kv(), sid, _session_from(t, client, {"sub": c["sub"], "email": c.get("email"), "name": c.get("name")},
                                    c.get("sid")))
    return sid


def _set_sid(resp: Response, sid: str) -> None:
    resp.set_cookie(SID_COOKIE, sid, max_age=MAX_AGE, path="/", secure=SECURE, httponly=True, samesite="lax")


def _drop(request: Request, resp: Response) -> None:
    if old := request.cookies.get(SID_COOKIE):
        try:
            _kv().delete(f"bff:sess:{_h(old)}")
        except UdcpError:
            pass
    resp.delete_cookie(SID_COOKIE, path="/", secure=SECURE, httponly=True, samesite="lax")


def access_token(request: Request) -> str | None:
    """The session's access token for this request (refreshed when close to expiry), or None without a session."""
    sid = request.cookies.get(SID_COOKIE)
    if not sid:
        return None
    kv = _kv()
    s = _load(kv, sid)
    if s is None or time.time() > s["created"] + MAX_AGE:
        return None
    if s["exp"] - time.time() > REFRESH_AT or not s.get("refresh"):
        return s["access"]
    if not kv.set(f"bff:lock:{_h(sid)}", "1", nx=True, ex=LOCK_TTL):
        return s["access"]  # another request is refreshing; this token is still valid for up to REFRESH_AT seconds
    try:
        t = _token({"grant_type": "refresh_token", "refresh_token": s["refresh"]}, s["client"])
    except UdcpError as e:
        if e.code == "AUTH.UNAUTHENTICATED":  # session ended at Keycloak, or a lost rotation: sign in again
            kv.delete(f"bff:sess:{_h(sid)}")
            return None
        return s["access"] if s["exp"] > time.time() else None
    finally:
        kv.delete(f"bff:lock:{_h(sid)}")
    _save(kv, sid, _session_from(t, s["client"], s["profile"], s.get("kcsid"), s["created"]))
    return t["access_token"]


def profile(request: Request) -> dict | None:
    sid = request.cookies.get(SID_COOKIE)
    s = _load(_kv(), sid) if sid else None
    return s["profile"] if s else None


def _verify_id_token(idt: str, nonce: str) -> None:
    from .auth import _jwks
    try:
        c = jwt.decode(idt, _jwks().get_signing_key_from_jwt(idt).key, algorithms=["RS256"], audience=CLIENT_ID,
                       issuer=OIDC_ISSUER, options={"require": ["exp", "iat", "nonce"]}, leeway=30)
    except jwt.PyJWTError:
        raise UdcpError("AUTH.UNAUTHENTICATED", "id token") from None
    if not hmac.compare_digest(str(c["nonce"]), nonce):
        raise UdcpError("AUTH.UNAUTHENTICATED", "nonce")


def _drop_kc(kv, kcsid: str) -> None:
    for h in kv.smembers(f"bff:kc:{kcsid}"):
        kv.delete(f"bff:sess:{h.decode() if isinstance(h, bytes) else h}")
    kv.delete(f"bff:kc:{kcsid}")


def end_kc_session(kcsid: str) -> None:
    """The user ended one of their Keycloak sessions from our console: drop the matching BFF sessions now."""
    _drop_kc(_kv(), kcsid)


# ---- routes (public: they create or end the session) ---------------------------------------------------------------

@router.get("/login")
def login(request: Request, next: str | None = None, action: str | None = None):  # noqa: A002 -- the console's name
    # unauthenticated and it writes to Valkey: bound per client IP (Caddy's X-Forwarded-For, trusted via uvicorn)
    if not ratelimit.take("ip", f"login:{request.client.host if request.client else '-'}", LOGIN_RATE, 600):
        raise UdcpError("RATE.LIMITED", "too many sign-in attempts from this address")
    state, nonce, verifier, pre = (secrets.token_urlsafe(32) for _ in range(4))
    challenge = urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    _kv().set(f"bff:login:{_h(pre)}", json.dumps({"state": state, "nonce": nonce, "verifier": verifier,
                                                   "next": safe_next(next)}), ex=LOGIN_TTL)
    q = {"client_id": CLIENT_ID, "response_type": "code", "scope": "openid email profile", "redirect_uri": CALLBACK,
         "state": state, "nonce": nonce, "code_challenge": challenge, "code_challenge_method": "S256",
         "kc_idp_hint": "google"}
    if action == "delete_account":
        q["kc_action"] = "delete_account"
    resp = RedirectResponse(f"{OIDC}/auth?{urlencode(q)}", 302, headers=NO_STORE)
    resp.set_cookie(LOGIN_COOKIE, pre, max_age=LOGIN_TTL, path="/", secure=SECURE, httponly=True, samesite="lax")
    return resp


@router.get("/callback")
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None):
    pre, kv = request.cookies.get(LOGIN_COOKIE), _kv()
    raw = kv.getdel(f"bff:login:{_h(pre)}") if pre else None
    pending = json.loads(raw) if raw else None
    if error or not code or not pending or not state or not hmac.compare_digest(state, pending["state"]):
        resp = RedirectResponse(f"{CONSOLE_URL}/", 302, headers=NO_STORE)  # deleted account, planted or stale callback
        _drop(request, resp)
    else:
        t = _token({"grant_type": "authorization_code", "code": code, "redirect_uri": CALLBACK,
                    "code_verifier": pending["verifier"]}, CLIENT_ID)
        _verify_id_token(t.get("id_token", ""), pending["nonce"])
        resp = RedirectResponse(f"{CONSOLE_URL}{safe_next(pending['next'])}", 302, headers=NO_STORE)
        _drop(request, resp)
        _set_sid(resp, _start(t, CLIENT_ID))
    resp.delete_cookie(LOGIN_COOKIE, path="/", secure=SECURE, httponly=True, samesite="lax")
    return resp


@router.get("/session")
def session(request: Request):
    """Who is signed in, for the console. 200 either way: a signed-out visitor is not an error."""
    if access_token(request) is None:
        return JSONResponse({"authenticated": False}, headers=NO_STORE)
    return JSONResponse({"authenticated": True, **(profile(request) or {})}, headers=NO_STORE)


@router.post("/logout", status_code=204)
def logout(request: Request):
    sid, resp = request.cookies.get(SID_COOKIE), Response(status_code=204, headers=NO_STORE)
    s = _load(_kv(), sid) if sid else None
    if s and s.get("refresh"):
        try:  # ends the Keycloak user session too (no browser redirect needed)
            httpx.post(f"{OIDC}/logout", data={"client_id": s["client"], "client_secret": _secret(s["client"]),
                                               "refresh_token": s["refresh"]}, timeout=5)
        except httpx.HTTPError:
            pass  # the local session still goes; Keycloak's ends on its own idle timeout
    _drop(request, resp)
    return resp


@router.post("/backchannel-logout")
async def backchannel_logout(request: Request):
    """Keycloak tells us a user session ended (account console, admin): drop our sessions for it."""
    from .auth import _jwks
    logout_token = (parse_qs((await request.body())[:16_384].decode(errors="replace")).get("logout_token") or [""])[0]
    try:
        c = jwt.decode(logout_token, _jwks().get_signing_key_from_jwt(logout_token).key, algorithms=["RS256"],
                       audience=CLIENT_ID, issuer=OIDC_ISSUER, options={"require": ["iat", "jti", "sid"]}, leeway=30)
    except jwt.PyJWTError:
        raise UdcpError("AUTH.UNAUTHENTICATED", "logout token") from None
    if LOGOUT_EVENT not in (c.get("events") or {}) or "nonce" in c:
        raise UdcpError("AUTH.UNAUTHENTICATED", "not a logout token")
    _drop_kc(_kv(), c["sid"])
    return Response(status_code=200, headers=NO_STORE)


# Development only (main.py registers it when APP_ENV=development and Google is not configured): sign in as
# dev@nexus.local without Google. The password comes from .env and is set by `make keycloak-sync`; the API holds no
# Keycloak admin credential.
DEV_EMAIL = "dev@nexus.local"
dev_router = APIRouter(prefix="/api/v1/auth")


@dev_router.post("/dev-login", status_code=204)
def dev_login(request: Request):
    if APP_ENV != "development" or not (pw := os.environ.get("DEV_LOGIN_PASSWORD")):
        raise UdcpError("VAL.NOT_FOUND", "dev login is off")
    # a development build put on a public host must not hand out the dev account
    if urlsplit(os.environ.get("CONSOLE_URL", "")).hostname not in ("localhost", "127.0.0.1") \
            or (request.client and request.client.host not in ("127.0.0.1", "::1", "localhost", "testclient")):
        raise UdcpError("VAL.NOT_FOUND", "dev login is local only")
    t = _token({"grant_type": "password", "username": DEV_EMAIL, "password": pw, "scope": "openid email profile"},
               "udcp-dev-tests")
    resp = Response(status_code=204, headers=NO_STORE)
    _drop(request, resp)
    _set_sid(resp, _start(t, "udcp-dev-tests"))
    return resp
