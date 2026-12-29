"""
Optional OpenTelemetry tracing hook.
Activates strictly when OTEL_ENABLED=true and opentelemetry SDK/exporter packages
are installed. Safely no-ops with zero runtime overhead otherwise.
"""

from contextlib import contextmanager
import logging
import os
from typing import Any, Dict, Iterator, Optional

logger = logging.getLogger("edufeedia.telemetry")

_TRACER = None
_INITIALIZED = False


def init_telemetry(app: Any, service_name: str = "edufeedia-api") -> bool:
    """Initializes OTel tracer provider & FastAPI instrumentation if explicitly enabled."""
    global _TRACER, _INITIALIZED
    if _INITIALIZED:
        return _TRACER is not None
    _INITIALIZED = True

    if os.getenv("OTEL_ENABLED", "false").lower() not in ("true", "1", "yes"):
        return False

    try:
        from opentelemetry import trace
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
        resource = Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", service_name)})
        provider = TracerProvider(resource=resource)

        if endpoint:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
            provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))

        trace.set_tracer_provider(provider)
        _TRACER = trace.get_tracer(service_name)

        try:
            from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
            FastAPIInstrumentor.instrument_app(app)
        except Exception as inst_err:
            logger.warning("FastAPI OTel auto-instrumentation skipped: %s", inst_err)

        logger.info("OpenTelemetry tracing initialized (endpoint=%s)", endpoint or "none")
        return True
    except Exception as exc:
        logger.warning("OpenTelemetry disabled (optional SDK unavailable): %s", exc)
        _TRACER = None
        return False


@contextmanager
def trace_span(name: str, attributes: Optional[Dict[str, Any]] = None) -> Iterator[None]:
    """Creates a tracing span when OTel is enabled; zero-cost no-op otherwise."""
    if _TRACER is None:
        yield
        return
    with _TRACER.start_as_current_span(name) as span:
        if attributes:
            for k, v in attributes.items():
                if v is not None:
                    span.set_attribute(k, str(v) if not isinstance(v, (bool, int, float)) else v)
        yield
