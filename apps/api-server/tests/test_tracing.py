from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import Status, StatusCode

from udcp import tracing
from udcp.traceexport import RedactingExporter

KEY = "sk-ant-" + "a" * 24


def _provider():
    mem = InMemorySpanExporter()
    p = TracerProvider()
    p.add_span_processor(SimpleSpanProcessor(RedactingExporter(mem)))
    return p, mem


def test_exported_spans_carry_no_secret_and_urls_only_to_origin():
    p, mem = _provider()
    with p.get_tracer("t").start_as_current_span("call") as s:
        s.set_attribute("url.full", f"https://api.example.com:8443/v1/items?api_key={KEY}")
        s.set_attribute("http.url", f"https://u:{KEY}@h.example/x/{KEY}")
        s.set_attribute("db.statement", f"select 1 -- password={KEY}")
        s.set_attribute("http.status_code", 500)
        s.set_attribute("http.request.header.x_api_key", [f"token={KEY}"])
        s.add_event("exception", {"exception.message": f"Bearer {KEY} refused"})
        s.set_status(Status(StatusCode.ERROR, f"token={KEY}"))
    [out] = mem.get_finished_spans()
    assert KEY not in repr(out.to_json())
    assert out.attributes["url.full"] == "https://api.example.com:8443"
    assert out.attributes["http.url"] == "https://h.example"
    assert out.attributes["http.status_code"] == 500
    assert out.status.status_code == StatusCode.ERROR


def test_job_span_joins_the_trace_of_the_request_that_queued_it(monkeypatch):
    p, mem = _provider()
    monkeypatch.setattr(trace, "get_tracer", p.get_tracer)
    tid = "4bf92f3577b34da6a3ce929d0e0e4736"
    with tracing.job_span("job dataset.ingest", tid):
        assert tracing.current_trace_id() == tid
    with tracing.job_span("job x", "not-a-trace-id"):  # old rows or garbage: a fresh trace, no crash
        assert tracing.current_trace_id() != tid
    assert len(mem.get_finished_spans()) == 2


def test_setup_is_off_without_collector(monkeypatch):
    monkeypatch.setenv("UDCP_OTLP_URL", "")
    assert tracing.setup("udcp-test") is False
    assert tracing.current_trace_id() is None


def test_setup_is_off_in_production_unless_opted_in(monkeypatch):
    monkeypatch.setenv("UDCP_OTLP_URL", "http://127.0.0.1:9")  # set for metrics alone
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("UDCP_OTLP_TRACES", raising=False)
    assert tracing.setup("udcp-test") is False


def test_setup_installs_log_redaction_first(monkeypatch):
    import logging
    monkeypatch.setenv("UDCP_OTLP_URL", "http://127.0.0.1:9")  # nothing listens; exporters only fail quietly
    monkeypatch.setattr(logging, "getLogRecordFactory", logging.getLogRecordFactory)
    base = logging.getLogRecordFactory()
    try:
        logging.setLogRecordFactory(logging.LogRecord)
        monkeypatch.setattr(tracing.trace, "set_tracer_provider", lambda p: None)
        monkeypatch.setattr(logging.getLogger(), "addHandler", lambda h: None)
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
        monkeypatch.setattr(HTTPXClientInstrumentor, "instrument", lambda self, **k: None)
        tracing.setup("udcp-worker-test")
        rec = logging.getLogger("w").makeRecord("w", logging.ERROR, "f", 1, f"password={KEY}", None, None)
        assert KEY not in rec.getMessage()
    finally:
        logging.setLogRecordFactory(base)
