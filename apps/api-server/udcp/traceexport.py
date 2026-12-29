"""The redacting span exporter (see tracing.py). Apart, so the OTel SDK is imported only when tracing is on."""
from urllib.parse import urlsplit

from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter
from opentelemetry.trace import Status

from .redact import redact

URL_KEYS = {"url.full", "http.url", "http.target", "url.query", "url.path"}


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
