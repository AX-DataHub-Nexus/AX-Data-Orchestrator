"""backup.py restore-check: only Neon's own default-privilege entries leave the pg_restore list."""
import os
import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parents[3] / "scripts"))
import backup  # noqa: E402

NEON = """\
4012; 826 16394 DEFAULT ACL public DEFAULT PRIVILEGES FOR SEQUENCES cloud_admin
4011; 826 16393 DEFAULT ACL public DEFAULT PRIVILEGES FOR TABLES cloud_admin
"""
OURS = """\
;
; Archive created at 2026-12-29 01:58:04 UTC
;     dbname: udcp
;     Dumped from database version: 18.7
;
; Selected TOC Entries:
;
8; 2615 16480 SCHEMA - platform udcp_owner
4001; 0 0 ACL - SCHEMA platform udcp_owner
240; 1259 16500 TABLE platform tenants udcp_owner
241; 1259 16501 TABLE public cloud_admin cloud_admin
3990; 0 16500 TABLE DATA platform tenants udcp_owner
4002; 0 0 ACL platform TABLE tenants udcp_owner
4003; 0 0 ACL public TABLE cloud_admin cloud_admin
4010; 826 16600 DEFAULT ACL platform DEFAULT PRIVILEGES FOR TABLES udcp_owner
"""


def test_only_neon_default_privileges_are_left_out():
    head, tail = OURS.split("4010;")
    assert backup.restorable(f"{head}{NEON}4010;{tail}") == OURS
    assert backup.restorable(OURS) == OURS


def test_a_success_is_recorded_and_a_missing_ops_mark_never_fails_the_run(monkeypatch, capsys):
    ran, valkey = [], []

    class Valkey:
        def __init__(self, **_):
            pass

        def set(self, key, _):
            valkey.append(key)
    monkeypatch.setattr(backup.redis, "Redis", Valkey)
    monkeypatch.setattr(backup, "targets", lambda: [{"name": "offsite"}])
    monkeypatch.setattr(backup, "dump", lambda db: b"dump")
    monkeypatch.setattr(backup, "seal", lambda name, data: data)
    monkeypatch.setattr(backup, "store", lambda *a, **k: True)
    monkeypatch.setattr(backup, "objects", lambda: 0)
    monkeypatch.setattr(backup, "sql", lambda db, q: ran.append(q) or b"")
    assert backup.backup() == 0 and ran[-1] == "select platform.ops_mark('backup')" and valkey == ["udcp:backup:last_ok"]

    def missing(db, q):
        raise RuntimeError("function platform.ops_mark(unknown) does not exist at db.internal")
    monkeypatch.setattr(backup, "sql", missing)
    assert backup.backup() == 0 and len(valkey) == 2
    out = capsys.readouterr().out
    assert "WARNING" in out and "db.internal" not in out
    ran.clear()
    monkeypatch.setattr(backup, "sql", lambda db, q: ran.append(q) or b"")
    monkeypatch.setattr(backup, "objects", lambda: 1)  # a partial failure leaves no success mark
    assert backup.backup() == 1 and not any("ops_mark" in q for q in ran)


def test_usage_check_covers_the_database_size(monkeypatch, capsys):
    from udcp import freetier, platform_admin
    monkeypatch.setattr(freetier, "usage", lambda: {"egress_bytes": (1, 100)})
    assert backup.usage_check() == 0 and "neon_storage_bytes" in capsys.readouterr().out
    monkeypatch.setitem(platform_admin.NEON_CAPS, "neon_storage_bytes", 1000)
    assert backup.usage_check() == 1 and "FAILED at 80% or more: neon_storage_bytes" in capsys.readouterr().out


@pytest.mark.skipif(not os.environ.get("PG_BACKUP_PASSWORD"), reason="SKIPPED: udcp_backup has no login here (PG_BACKUP_PASSWORD)")
def test_the_backup_role_records_a_mark_the_console_reads():
    from sqlalchemy import create_engine, text

    from udcp.config import db_url
    from udcp.db import engine
    b = create_engine(db_url("backup"))
    with b.begin() as c:
        c.execute(text("select platform.ops_mark('backup')"))
    b.dispose()
    with engine.connect() as c:
        assert c.execute(text("select now() - at < interval '1 minute' from platform.admin_ops_marks() where kind = 'backup'")).scalar()
