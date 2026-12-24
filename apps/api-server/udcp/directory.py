"""Members whose Keycloak identity is gone (P1): an identity deleted at Keycloak without DELETE /api/v1/me first
(an operator removed it, or the account flow ran on its own) leaves memberships behind. The worker asks Keycloak,
read-only, whether each member still exists, and removes the leftovers.

- Read-only: the `udcp-directory` client's service account holds only realm-management/view-users, plus the
  kc-admin-api scope Keycloak 26.8+ needs (make keycloak-sync). The API process never holds it; only the worker does.
- Only a definite 404 counts as deleted; any other answer stops the pass, so an outage never removes members.
- The last owner of a workspace stays (the DB refuses, UT002): the workspace keeps an owner of record and the
  pass logs it for an operator.
"""
import logging
import os
import re

import httpx
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from .audit import record
from .config import OIDC_ISSUER
from .provisioning import system_engine

log = logging.getLogger("udcp.directory")
CLIENT, EVERY, BATCH = "udcp-directory", 6 * 3600, 500
ADMIN = OIDC_ISSUER.replace("/realms/", "/admin/realms/", 1)
TOKEN = f"{OIDC_ISSUER}/protocol/openid-connect/token"
KC_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")  # Keycloak subjects only


def deleted_subjects(subs: list[str], token: str) -> list[str]:
    gone = []
    with httpx.Client(timeout=5, headers={"Authorization": f"Bearer {token}"}) as c:
        for sub in subs:
            r = c.get(f"{ADMIN}/users/{sub}")
            if r.status_code == 404:
                gone.append(sub)
            elif r.status_code != 200:
                raise RuntimeError(f"directory lookup answered {r.status_code}")
    return gone


def _remove(sub: str) -> int:
    removed = 0
    with system_engine().begin() as s:
        for tid in s.execute(text("select tenant_id from platform.memberships where user_sub = :u"), {"u": sub}).scalars().all():
            try:
                with s.begin_nested():
                    s.execute(text("delete from platform.conversations where tenant_id = :t and user_sub = :u"), {"t": tid, "u": sub})
                    s.execute(text("delete from platform.memberships where tenant_id = :t and user_sub = :u"), {"t": tid, "u": sub})
                    record(s, tid, "system:worker", "member.identity_deleted", "member", sub, None)
                removed += 1
            except DBAPIError:
                log.warning("deleted identity is the last owner of workspace %s; left in place", tid)
    return removed


def sweep_deleted(force: bool = False) -> int:
    """-> memberships removed. Off without KEYCLOAK_DIRECTORY_CLIENT_SECRET; at most one pass per EVERY seconds."""
    secret = os.environ.get("KEYCLOAK_DIRECTORY_CLIENT_SECRET")
    if not secret:
        return 0
    from .notify import _first
    if not force and not _first("udcp:directory:sweep", EVERY, down=False):
        return 0
    r = httpx.post(TOKEN, timeout=5,
                   data={"grant_type": "client_credentials", "client_id": CLIENT, "client_secret": secret})
    r.raise_for_status()
    with system_engine().connect() as s:
        # shortcut: a random BATCH per pass, so a large directory is covered over several passes
        subs = s.execute(text("select user_sub from (select distinct user_sub from platform.memberships) m "
                              "order by random() limit :n"), {"n": BATCH}).scalars().all()
    return sum(_remove(sub) for sub in deleted_subjects([x for x in subs if KC_ID.match(x)], r.json()["access_token"]))
