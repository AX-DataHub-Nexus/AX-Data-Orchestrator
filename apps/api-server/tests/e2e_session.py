"""Test helper for the console E2E suite (apps/control-center/e2e), not product code.

`python tests/e2e_session.py` makes a throwaway test identity (tests/idp.py) with one zz_test_ workspace and a real
BFF session (session.start, the callback's own function), and prints {"cookie", "sid", "user_id", "tenant_id"} as JSON.
`python tests/e2e_session.py delete <user id>` ends that identity's sessions; `make test-clean` removes the workspace.
"""
import json
import os
import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]

if os.environ.get("APP_ENV") != "development":  # same rule as make test-clean
    sys.exit("e2e_session: APP_ENV must be development")

from fastapi.testclient import TestClient  # noqa: E402

import idp  # noqa: E402
from udcp import session  # noqa: E402

if sys.argv[1:2] == ["delete"]:
    session.end_all(sys.argv[2])
    sys.exit(0)

from udcp.main import app  # noqa: E402

u = idp.User()
sid = u.token()
r = TestClient(app).post("/api/v1/tenants", headers={"Cookie": f"{session.SID_COOKIE}={sid}", "X-CSRF": "1"},
                         json={"slug": "zz_test_e2e_" + os.urandom(4).hex(), "name": "E2E"})
r.raise_for_status()
print(json.dumps({"cookie": session.SID_COOKIE, "sid": sid, "user_id": u.id, "tenant_id": r.json()["id"]}))
