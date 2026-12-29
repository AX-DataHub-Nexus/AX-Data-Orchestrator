"""backup.py restore-check: only Neon's own default-privilege entries leave the pg_restore list."""
import sys
from pathlib import Path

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
