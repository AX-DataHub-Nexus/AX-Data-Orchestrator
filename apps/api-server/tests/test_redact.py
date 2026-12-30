import logging

from udcp.redact import install, redact

CANARIES = [
    "sk-ant-api03-AAAAAAAAAAAAAAAAAAAA", "ghp_AAAAAAAAAAAAAAAAAAAAAAAA", "AKIAABCDEFGHIJKLMNOP",
    "Bearer abcdefghijklmnop", "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlc2ln",
]


def test_redact_patterns():
    for c in CANARIES:
        assert c not in redact(f"value {c} end"), c
    assert "s3cr3t" not in redact("postgresql://user:s3cr3t@host:5432/db")
    assert "s3cr3t" not in redact('{"api_key": "s3cr3t"}')
    assert redact("plain message") == "plain message"


def test_log_record_factory_redacts_args_and_traceback(caplog):
    install()
    log = logging.getLogger("udcp.test")
    with caplog.at_level(logging.INFO):
        log.info("key %s", CANARIES[0])
        try:
            raise ValueError(f"token={CANARIES[1]}")
        except ValueError:
            log.exception("failed")
    assert CANARIES[0] not in caplog.text and CANARIES[1] not in caplog.text


def test_uvicorn_access_keeps_its_args_tuple_and_redacts_them():
    from uvicorn.logging import AccessFormatter
    install()
    rec = logging.getLogger("uvicorn.access").makeRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", f"/x?token={CANARIES[0]}", "1.1", 200), None)
    line = AccessFormatter('%(client_addr)s "%(request_line)s" %(status_code)s').format(rec)  # raised TypeError before
    assert "GET /x" in line and CANARIES[0] not in line


def test_operator_searches_stay_out_of_the_access_log():
    install()
    rec = logging.getLogger("uvicorn.access").makeRecord(
        "uvicorn.access", logging.INFO, "f", 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:1", "GET", "/api/v1/admin/members?q=hong%40example.com", "1.1", 200), None)
    assert rec.getMessage() == '127.0.0.1:1 - "GET /api/v1/admin/members HTTP/1.1" 200'


def test_object_keys_and_filters_stay_out_of_the_access_log():
    install()
    for path in ("patient?where=phone:eq:010-1234-5678&sort=phone", "patient/900101-1234567", "patient/900101-1234567/links/visits?limit=5"):
        rec = logging.getLogger("uvicorn.access").makeRecord(
            "uvicorn.access", logging.INFO, "f", 1, '%s - "%s %s HTTP/%s" %d',
            ("127.0.0.1:1", "GET", "/api/v1/ontology/objects/" + path, "1.1", 200), None)
        assert rec.getMessage() == '127.0.0.1:1 - "GET /api/v1/ontology/objects/patient HTTP/1.1" 200'
