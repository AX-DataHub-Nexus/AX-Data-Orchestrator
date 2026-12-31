"""Tests run against the real compose Postgres (make up + make migrate). No DB mocks."""
import os
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("UDCP_FREE_TIER_GUARD", "off")  # before .env: only test_freetier turns the guard on
os.environ.setdefault("UDCP_OTLP_URL", "")  # tests never push ops metrics (udcp.metrics)
for cap in ("UDCP_TENANTS_SERVICE_PER_DAY", "UDCP_INVITES_SERVICE_PER_DAY", "UDCP_INVITES_PER_RECIPIENT"):
    os.environ.setdefault(cap, "1000000")  # service-wide daily caps: many test runs a day share one Valkey
os.environ["FIRECRAWL_API_KEY"] = ""  # before .env: no test spends a real credit
os.environ.setdefault("UDCP_BILLING", "on")  # before .env: the top-up tests need it, .env.example says off
# before .env: tests mail the local Mailpit only, never the real provider .env may name
os.environ.update(MAIL_TRANSPORT="smtp", SMTP_HOST="127.0.0.1", SMTP_STARTTLS="0", SMTP_USER="", SMTP_PASSWORD="",
                  SMTP_PORT=os.environ.get("MAILPIT_SMTP_PORT") or "11025")
_env = Path(__file__).resolve().parents[3] / ".env"
for line in _env.read_text().splitlines() if _env.exists() else ():  # none: a worktree run with everything in the environment
    if "=" in line and not line.lstrip().startswith("#"):
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip())

from sqlalchemy import text  # noqa: E402

from udcp.db import tenant_session  # noqa: E402
from udcp.provisioning import create_tenant  # noqa: E402


def make_tenant() -> uuid.UUID:
    return create_tenant("zz_test_" + uuid.uuid4().hex[:12], "test")  # only udcp_system may create tenants


@pytest.fixture
def tenant() -> uuid.UUID:
    return make_tenant()


@pytest.fixture
def other_tenant() -> uuid.UUID:
    return make_tenant()


def new_job(tid: uuid.UUID, **cols) -> uuid.UUID:
    with tenant_session(tid) as s:
        return s.execute(text("insert into platform.jobs (tenant_id, kind, state) values (:t, 'test', :st) returning id"),
                         {"t": tid, "st": cols.get("state", "QUEUED")}).scalar_one()
