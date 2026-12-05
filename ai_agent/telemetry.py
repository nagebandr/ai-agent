"""Structured events and optional OpenTelemetry export."""

import json
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from datetime import UTC, datetime
from time import perf_counter
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider

try:
    from opentelemetry import trace
    from opentelemetry.trace.propagation.tracecontext import (
        TraceContextTextMapPropagator,
    )
except ImportError:
    trace = None

type Attribute = str | int | float | bool

_logger = logging.getLogger(__name__)
_provider: ContextVar["TracerProvider | None"] = ContextVar(
    "agent_trace_provider", default=None
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
                "level": record.levelname,
                "event": record.getMessage(),
                **getattr(record, "event_fields", {}),
            },
            ensure_ascii=False,
        )


def configure_logging() -> None:
    logger = logging.getLogger("ai_agent")
    if not any(
        isinstance(handler.formatter, JsonFormatter) for handler in logger.handlers
    ):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


@contextmanager
def tracing_from_env() -> Iterator[None]:
    if not (
        os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        or os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    ):
        yield
        return
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
    except ImportError:
        raise ValueError("Install ai-agent[telemetry] to enable OTLP export.") from None

    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": os.getenv("OTEL_SERVICE_NAME", "ai-agent")}
        )
    )
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    token = _provider.set(provider)
    try:
        yield
    finally:
        _provider.reset(token)
        provider.shutdown()


def trace_headers() -> dict[str, str]:
    headers: dict[str, str] = {}
    if trace is not None:
        TraceContextTextMapPropagator().inject(headers)
    return headers


@contextmanager
def observe(event: str, **fields: Attribute) -> Iterator[dict[str, Attribute]]:
    started = perf_counter()
    scope = (
        trace.get_tracer(
            __name__, tracer_provider=_provider.get()
        ).start_as_current_span(
            event, record_exception=False, set_status_on_exception=False
        )
        if trace is not None
        else nullcontext()
    )
    with scope as span:
        try:
            yield fields
        except Exception as exc:
            fields["error.type"] = type(exc).__name__
            raise
        finally:
            fields["duration_ms"] = round((perf_counter() - started) * 1000, 3)
            fields["status"] = "error" if "error.type" in fields else "ok"
            if span is not None:
                span.set_attributes(fields)
                if "error.type" in fields:
                    span.set_status(trace.StatusCode.ERROR)
                context = span.get_span_context()
                if context.is_valid:
                    fields["trace_id"] = f"{context.trace_id:032x}"
                    fields["span_id"] = f"{context.span_id:016x}"
            _logger.info(event, extra={"event_fields": fields})
