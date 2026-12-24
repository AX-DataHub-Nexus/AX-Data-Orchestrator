"""GraphQL, Elasticsearch and MCP connections: the user gives an address, the preset fixes how it is tested.
Elasticsearch is a real server (fixtures profile); MCP is the official reference server (npx); GraphQL is a local stub (mock)."""
import base64
import json
import os
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

import kc
from test_connections import client, run_test, user  # noqa: F401  (user is a fixture)
from test_members import h, workspace

pytestmark = pytest.mark.skipif(not kc.reachable(), reason="SKIPPED: Keycloak not reachable (make up)")
ES_PORT = int(os.environ.get("ES_FIXTURE_PORT", "19200"))
ES_PASSWORD = os.environ.get("ES_FIXTURE_PASSWORD")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class GraphQLStub(BaseHTTPRequestHandler):  # mock: answers like a GraphQL server over HTTP POST
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        ok = self.headers.get("Authorization") == "Bearer good" and body == {"query": "{ __typename }"}
        out = {"data": {"__typename": "Query"}} if ok else {"errors": [{"message": "unauthenticated"}]}
        raw = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


@pytest.fixture
def gql():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), GraphQLStub)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1]
    srv.shutdown()


@pytest.fixture(scope="module")
def mcp():
    if not shutil.which("npx"):
        pytest.skip("SKIPPED: npx not installed (MCP reference server)")
    port = _free_port()
    p = subprocess.Popen(["npx", "-y", "@modelcontextprotocol/server-everything@latest", "streamableHttp"],
                         env=os.environ | {"PORT": str(port)}, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.5)
        else:
            pytest.skip("SKIPPED: MCP reference server did not start")
        yield port
    finally:
        p.terminate()
        p.wait(10)


def _es_up() -> bool:
    try:
        return bool(ES_PASSWORD) and httpx.get(f"http://127.0.0.1:{ES_PORT}/", auth=("elastic", ES_PASSWORD), timeout=3).status_code == 200
    except httpx.HTTPError:
        return False


def make(owner, tid, preset, endpoint, auth, secret=None, status=201, **extra):
    r = client.post("/api/v1/connections", headers=h(owner, tid), json={
        "preset": preset, "name": "c-" + os.urandom(3).hex(), "auth_type": auth, "config": {"endpoint": endpoint} | extra,
        **({"secret": secret} if secret else {})})
    assert r.status_code == status, r.text
    return r.json()


def test_graphql_posts_a_typename_query_mock(user, gql, monkeypatch):  # noqa: F811
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{gql}")
    owner = user()
    tid = workspace(owner)
    url = f"http://127.0.0.1:{gql}/graphql"
    assert run_test(owner, tid, make(owner, tid, "graphql", url, "bearer", {"value": "good"})["id"])["result"] == "CONNECTED"
    r = run_test(owner, tid, make(owner, tid, "graphql", url, "bearer", {"value": "bad"})["id"])
    assert (r["result"], r["error_code"]) == ("CONNECTION_FAILED", "NET.UNEXPECTED_RESPONSE")  # 200 with errors only
    make(owner, tid, "graphql", url, "none", status=422, test_path="/x")  # the address only
    make(owner, tid, "graphql", "ftp://x", "none", status=422)
    c = make(owner, tid, "graphql", url, "none")
    r = client.post("/api/v1/datasets", headers=h(owner, tid), json={"connection_id": c["id"], "name": "d", "path": "/"})
    assert r.status_code == 422  # ingest is a GET: not for a POST-only service


@pytest.mark.skipif(not _es_up(), reason="SKIPPED: Elasticsearch fixture not running (make fixtures)")
def test_elasticsearch_real_basic_and_api_key(user, monkeypatch):  # noqa: F811
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{ES_PORT}")
    owner = user()
    tid = workspace(owner)
    url = f"http://127.0.0.1:{ES_PORT}"
    c = make(owner, tid, "elasticsearch", url, "basic", {"username": "elastic", "password": ES_PASSWORD})
    assert ES_PASSWORD not in json.dumps(c)
    assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"
    r = run_test(owner, tid, make(owner, tid, "elasticsearch", url, "basic", {"username": "elastic", "password": "wrong"})["id"])
    assert (r["result"], r["error_code"]) == ("AUTH_FAILED", "AUTH.INVALID_CREDENTIALS")
    key = httpx.post(f"{url}/_security/api_key", auth=("elastic", ES_PASSWORD), json={"name": "zz_test", "expiration": "1h"}).json()
    try:
        c = make(owner, tid, "elasticsearch", url, "api_key", {"value": key["encoded"]})
        assert run_test(owner, tid, c["id"])["result"] == "CONNECTED"
        bad = base64.b64encode(f"{key['id']}:wrong".encode()).decode()
        r = run_test(owner, tid, make(owner, tid, "elasticsearch", url, "api_key", {"value": bad})["id"])
        assert r["result"] == "AUTH_FAILED"
    finally:
        httpx.request("DELETE", f"{url}/_security/api_key", auth=("elastic", ES_PASSWORD), json={"ids": [key["id"]]})


def test_mcp_real_initialize_over_streamable_http(user, mcp, monkeypatch):  # noqa: F811
    monkeypatch.setenv("UDCP_EGRESS_ALLOWLIST", f"127.0.0.1:{mcp}")
    owner = user()
    tid = workspace(owner)
    r = run_test(owner, tid, make(owner, tid, "mcp", f"http://127.0.0.1:{mcp}/mcp", "none")["id"])
    assert r["result"] == "CONNECTED", r  # the reply comes as an event stream; its data line carries the result
    r = run_test(owner, tid, make(owner, tid, "mcp", f"http://127.0.0.1:{mcp}/nope", "none")["id"])
    assert r["result"] == "CONNECTION_FAILED"
