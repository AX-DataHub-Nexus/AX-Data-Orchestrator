"""Traces and logs to the collector (ADR-0008: one trace_id from API request to job to AI call; Tempo and Loki).

Opt-in like metrics: runs only when UDCP_OTLP_URL is set (tests set it empty). Spans leave through one exporter that
runs every string attribute, event attribute and status text through redact(), and cuts URLs to their origin,
because connector URLs are typed by tenants and may carry a key in the path or query. Log records are already
redacted when they are created (redact.install, which setup makes sure of), so they ship as they are.
"""
import logging
import os
import re
import secrets
from urllib.parse import urlsplit

from opentelemetry import context, trace
from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.logging.handler import LoggingHandler
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import Event, ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import NonRecordingSpan, SpanContext, Status, TraceFlags

from . import freetier  # exporters' bytes count against the free egress (ADR-0015 §8)
from .redact import install as install_redaction, redact

URL_KEYS = {"url.full", "http.url", "http.target", "url.query", "url.path"}
HEX32 = re.compile(r"^[0-9a-f]{32}$")


def _origin(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.hostname}{f':{u.port}' if u.port else ''}" if u.hostname else "[REDACTED]"


def _attrs(a) -> dict:
    out = {}
    for k, v in (a or {}).items():
        if k in URL_KEYS and isinstance(v, str):
            v = _origin(v) if "://" in v else "[REDACTED]"
        elif isinstance(v, str):
            v = redact(v)
        elif isinstance(v, (list, tuple)):
            v = [redact(x) if isinstance(x, str) else x for x in v]
        out[k] = v
    return out


def clean(s: ReadableSpan) -> ReadableSpan:
    # shortcut: redact() finds secrets, not personal data; an exception message (e.g. a unique-violation DETAIL
    # naming an email) still reaches Tempo. Tempo is operator-only; drop exception.message if that changes.
    return ReadableSpan(
        name=s.name, context=s.context, parent=s.parent, resource=s.resource, attributes=_attrs(s.attributes),
        events=[Event(e.name, _attrs(e.attributes), e.timestamp) for e in s.events], links=s.links, kind=s.kind,
        status=Status(s.status.status_code, redact(s.status.description) if s.status.description else None),
        start_time=s.start_time, end_time=s.end_time, instrumentation_scope=s.instrumentation_scope)


class RedactingExporter(SpanExporter):
    def __init__(self, inner: SpanExporter):
        self.inner = inner

    def export(self, spans):
        return self.inner.export([clean(s) for s in spans])

    def shutdown(self):
        self.inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self.inner.force_flush(timeout_millis)


def setup(service: str, app=None, engine=None) -> bool:
    url = os.environ.get("UDCP_OTLP_URL", "").rstrip("/")
    if not url:
        return False
    install_redaction()  # log records leave the process from here on: never without it (the worker had none)
    resource = Resource.create({"service.name": service})
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(RedactingExporter(OTLPSpanExporter(endpoint=url + "/v1/traces", session=freetier.metered_session()))))
    trace.set_tracer_provider(provider)
    logs = LoggerProvider(resource=resource)
    logs.add_log_record_processor(BatchLogRecordProcessor(OTLPLogExporter(endpoint=url + "/v1/logs", session=freetier.metered_session())))
    logging.getLogger().addHandler(LoggingHandler(logging.INFO, logs))

    from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
    from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
    HTTPXClientInstrumentor().instrument()  # AI providers and REST connectors
    if engine is not None:  # engines made before setup are not patched; pass them in
        SQLAlchemyInstrumentor().instrument(engine=engine)
    if app is not None:
        from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
        FastAPIInstrumentor.instrument_app(app, excluded_urls="/api/v1/health,/api/v1/status",
                                           exclude_spans=["receive", "send"])
    return True


def current_trace_id() -> str | None:
    ctx = trace.get_current_span().get_span_context()
    return format(ctx.trace_id, "032x") if ctx.is_valid else None


def job_span(name: str, trace_id: str | None):
    """A span for one job run, placed in the trace of the request that queued it (jobs.trace_id)."""
    parent = context.get_current()
    if trace_id and HEX32.match(trace_id) and int(trace_id, 16):
        remote = SpanContext(int(trace_id, 16), secrets.randbits(64) or 1, is_remote=True,
                             trace_flags=TraceFlags(TraceFlags.SAMPLED))
        parent = trace.set_span_in_context(NonRecordingSpan(remote))
    return trace.get_tracer("udcp.worker").start_as_current_span(name, context=parent)
