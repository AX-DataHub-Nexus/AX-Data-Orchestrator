"""OpenAPI research: real HTTP server on loopback serving real spec documents (JSON and YAML), parsed end to end."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

import idp
from test_members import h, workspace
from udcp import research
from udcp.errors import UdcpError
from udcp.main import app

client = TestClient(app, raise_server_exceptions=False)

V3 = {
    "openapi": "3.0.3", "info": {"title": "Shop API", "version": "2"},
    "servers": [{"url": "/v2"}],
    "components": {
        "securitySchemes": {"key": {"type": "apiKey", "in": "header", "name": "X-Shop-Key"}},
        "schemas": {
            "Order": {"type": "object", "properties": {"id": {"type": "integer"}, "total": {"type": "number"},
                                                        "customer": {"$ref": "#/components/schemas/Customer"}}},
            "Customer": {"type": "object", "properties": {"email": {"type": "string"}}},
            "Loop": {"$ref": "#/components/schemas/Loop"},
        },
    },
    "paths": {
        "/orders": {"get": {"summary": "List orders",
                            "parameters": [{"name": "page", "in": "query"}, {"name": "limit", "in": "query"}],
                            "responses": {"200": {"content": {"application/json": {"schema": {
                                "type": "object", "properties": {"data": {"type": "array",
                                                                         "items": {"$ref": "#/components/schemas/Order"}}}}}}}}}},
        "/orders/{id}": {"get": {"parameters": [{"name": "id", "in": "path", "required": True}],
                                 "responses": {"200": {"content": {"application/json": {
                                     "schema": {"$ref": "#/components/schemas/Order"}}}}}}},
        "/loop": {"get": {"responses": {"200": {"content": {"application/json": {
            "schema": {"$ref": "#/components/schemas/Loop"}}}}}}},
        "/remote": {"get": {"responses": {"200": {"content": {"application/json": {
            "schema": {"$ref": "https://evil.example/schema.json"}}}}}}},
        "/orders/export": {"post": {"responses": {"200": {}}}},  # writes are never offered
    },
}
V2_YAML = b"""swagger: "2.0"
info: {title: Legacy, version: "1"}
host: legacy.example
basePath: /api
schemes: [https]
securityDefinitions:
  basic: {type: basic}
paths:
  /users:
    get:
      responses:
        "200":
          schema:
            type: array
            items: {type: object, properties: {name: {type: string}}}
"""
DOCS = {"/v3.json": json.dumps(V3).encode(), "/v2.yaml": V2_YAML, "/html": b"<html>login</html>",
        "/yaml-bomb": b"!!python/object/apply:os.system ['echo pwned']",
        "/laughs": b"a: &a [x, x]\nb: &b [*a, *a]\nc: &c [*b, *b]\nopenapi: '3.0.0'\npaths: {}\n",
        "/deep": b"[" * 100_000 + b"]" * 100_000,
        "/odd": json.dumps({"openapi": "3.0.0", "paths": ["not", "a", "map"], "servers": "x"}).encode()}


class Spec(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        body = DOCS.get(self.path)
        self.send_response(200 if body else 404)
        self.end_headers()
        self.wfile.write(body or b"")

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def base():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Spec)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture(autouse=True)
def allow(base, monkeypatch):
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", base.split("//")[1])


def test_openapi3_lists_get_operations_records_auth_and_a_connection_draft(base):
    r = research.fetch(base + "/v3.json")
    assert r["title"] == "Shop API" and r["base_url"] == base + "/v2"
    paths = [o["path"] for o in r["operations"]]
    assert "/orders/export" not in paths and paths[0] == "/orders"  # lists first, writes never
    orders = r["operations"][0]
    assert orders["records_path"] == "data" and orders["pagination"] == ["limit", "page"] and orders["ready"]
    assert [f["name"] for f in orders["fields"]] == ["id", "total", "customer"]
    detail = next(o for o in r["operations"] if o["path"] == "/orders/{id}")
    assert detail["ready"] is False and detail["records_path"] is None
    assert r["auth"]["preferred"] == {"auth_type": "api_key", "header_name": "X-Shop-Key", "supported": True}
    assert r["connection_draft"] == {"preset": "custom_rest", "name": "Shop API", "auth_type": "api_key",
                                     "config": {"endpoint": base + "/v2", "test_path": "/orders", "header_name": "X-Shop-Key"}}
    loop = next(o for o in r["operations"] if o["path"] == "/loop")
    remote = next(o for o in r["operations"] if o["path"] == "/remote")
    assert loop["fields"] == [] and remote["fields"] == []  # cycles end, remote refs are not fetched


def test_swagger2_yaml(base):
    r = research.fetch(base + "/v2.yaml")
    assert r["base_url"] == "https://legacy.example/api" and r["operations"][0]["records_path"] == ""
    assert r["connection_draft"]["auth_type"] == "basic"


@pytest.mark.parametrize("path", ["/html", "/yaml-bomb", "/missing", "/laughs", "/deep", "/odd"])
def test_not_a_spec_is_rejected(base, path):
    with pytest.raises(UdcpError) as e:
        research.fetch(base + path)
    assert e.value.code == "VAL.INVALID_SPEC"


def test_private_address_is_blocked(monkeypatch):
    monkeypatch.delenv("UDCP_EGRESS_ALLOWLIST")
    with pytest.raises(UdcpError) as e:
        research.fetch("https://169.254.169.254/openapi.json")
    assert e.value.code == "NET.EGRESS_BLOCKED"


@pytest.mark.skipif(not idp.reachable(), reason="SKIPPED: Valkey not reachable (make up)")
def test_api_route_and_draft_is_accepted_by_connections(base):
    u = idp.User()
    try:
        tid = workspace(u)
        r = client.post("/api/v1/research/openapi", headers=h(u, tid), json={"url": base + "/v3.json"})
        assert r.status_code == 200, r.text
        draft = r.json()["connection_draft"] | {"secret": {"value": "k" * 40}}
        c = client.post("/api/v1/connections", headers=h(u, tid), json=draft)
        assert c.status_code == 201, c.text
    finally:
        u.delete()


def test_real_public_spec_when_network_allows():
    try:
        r = research.fetch("https://petstore3.swagger.io/api/v3/openapi.json")
    except UdcpError as e:
        pytest.skip(f"SKIPPED: public network unavailable ({e.code})")
    assert r["operations"] and r["base_url"]
