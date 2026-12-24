"""Test helper for the console E2E suite (apps/control-center/e2e), not product code.

`python tests/e2e_session.py` makes a throwaway Keycloak user (realm udcp, dev test client) with one zz_test_
workspace and a real BFF session, and prints {"cookie", "sid", "user_id", "tenant_id"} as JSON.
`python tests/e2e_session.py delete <user id>` removes that user; `make test-clean` removes the workspace.
"""
import json
import os
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]
import httpx  # noqa: E402

import kc  # noqa: E402

if os.environ.get("APP_ENV") != "development":  # same rule as make test-clean
    sys.exit("e2e_session: APP_ENV must be development")

if sys.argv[1:2] == ["delete"]:
    httpx.delete(f"{kc.BASE}/admin/realms/udcp/users/{sys.argv[2]}", headers=kc._admin()).raise_for_status()
    sys.exit(0)

from fastapi.testclient import TestClient  # noqa: E402

from udcp import session  # noqa: E402
from udcp.main import app  # noqa: E402

u = kc.User()
t = httpx.post(f"{kc.BASE}/realms/udcp/protocol/openid-connect/token", data={
    "grant_type": "password", "client_id": "udcp-dev-tests", "client_secret": os.environ["KEYCLOAK_DEV_TEST_CLIENT_SECRET"],
    "username": u.email, "password": u.password, "scope": "openid email profile"})
t.raise_for_status()
r = TestClient(app).post("/api/v1/tenants", headers={"Authorization": "Bearer " + t.json()["access_token"]},
                         json={"slug": "zz_test_e2e_" + os.urandom(4).hex(), "name": "E2E"})
r.raise_for_status()
print(json.dumps({"cookie": session.SID_COOKIE, "sid": session._start(t.json(), "udcp-dev-tests"),
                  "user_id": u.id, "tenant_id": r.json()["id"]}))
