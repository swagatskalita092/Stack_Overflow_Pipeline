"""One trace per investigation: which step ran, how long it took, what it cost.

Uses OpenTelemetry with its GenAI attribute names, so the same spans can go to
a local file, or to any OpenTelemetry backend (Langfuse, Jaeger, Grafana) by
setting OTEL_EXPORTER_OTLP_ENDPOINT. Nothing is traced until `configure()` is
called.

Spans never contain log lines, prompts, quotes or model text. Logs can hold
personal data or planted instructions, and a trace store is one more place for
them to leak from. Only names, counts, times and fixed category labels are
recorded (see tests/test_oncall_tracing.py).
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from langgraph.errors import GraphBubbleUp
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor, SpanExporter, SpanExportResult

_provider: TracerProvider | None = None


class JsonlExporter(SpanExporter):
    """Appends one JSON object per finished span."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def export(self, spans: list[ReadableSpan]) -> SpanExportResult:
        with self.path.open("a", encoding="utf-8") as f:
            for s in spans:
                f.write(json.dumps({
                    "trace_id": f"{s.context.trace_id:032x}",
                    "span_id": f"{s.context.span_id:016x}",
                    "parent_id": f"{s.parent.span_id:016x}" if s.parent else None,
                    "name": s.name,
                    "start_ns": s.start_time,
                    "ms": round((s.end_time - s.start_time) / 1e6, 2),
                    "error": s.attributes.get("error.type"),
                    "attributes": dict(s.attributes),
                }) + "\n")
        return SpanExportResult.SUCCESS


def configure(path: str | Path | None = None) -> None:
    """Start tracing to a JSONL file and, if configured in the environment, over OTLP."""
    global _provider
    shutdown()
    _provider = TracerProvider(resource=Resource.create({"service.name": "oncall-agent"}))
    if path:
        _provider.add_span_processor(SimpleSpanProcessor(JsonlExporter(Path(path))))
    if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        _provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))


def shutdown() -> None:
    global _provider
    if _provider:
        _provider.shutdown()
    _provider = None


@contextmanager
def span(name: str, **attributes: Any) -> Iterator[trace.Span]:
    """A span that records the type of an error but never its message."""
    if _provider is None:
        yield trace.INVALID_SPAN
        return
    attrs = {k.replace("__", "."): v for k, v in attributes.items() if v is not None}
    with _provider.get_tracer("oncall_agent").start_as_current_span(
            name, attributes=attrs, record_exception=False, set_status_on_exception=False) as s:
        try:
            yield s
        except GraphBubbleUp:  # LangGraph stopping for the approval question is not an error
            s.set_attribute("oncall.waiting_for_approval", True)
            raise
        except Exception as exc:
            s.set_attribute("error.type", type(exc).__name__)
            s.set_status(trace.StatusCode.ERROR)
            raise
