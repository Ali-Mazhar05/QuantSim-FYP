"""Distributed tracing for every service (NFR-OBS-001; task A20, plan item I2-68).

OpenTelemetry, switched on by one setting: with ``QS_OTEL_ENDPOINT`` set (an OTLP/HTTP
collector such as ``http://jaeger:4318``) each service exports its spans there; without it
the OpenTelemetry API stays a no-op and nothing is sent, so tracing costs nothing where it
is off. One trace follows a request across every hop it causes:

1. **Server**: FastAPI's own telemetry starts a span per request, continuing the caller's
   trace from its ``traceparent`` header (W3C Trace Context) or starting one, and names it
   by the route template. The template's request middleware binds its trace id into the
   structured logs as ``trace_id`` (:func:`bound_trace_id`), so a log line leads to its
   trace.
2. **Service calls** (:func:`inject_headers`, from K3's ``ServiceClient``): every call to
   another service carries ``traceparent``, so the callee's server span joins the trace.
3. **Jobs** (:func:`job_payload_context` and :func:`trace_job`, from K1): a service that
   adds :func:`job_payload_context` to a job's payload stores the request's ``traceparent``
   under :data:`TRACE_KEY`; K1's worker runs every handler in a span that continues that
   trace when the payload has one (a new trace otherwise), so the asynchronous work and the
   calls it makes (a feed read, say) appear in the same trace as the request that queued it.
"""

from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from typing import Any

import structlog
from opentelemetry import propagate, trace
from opentelemetry.trace import Span, SpanKind, Status, StatusCode

__all__ = [
    "TRACE_KEY",
    "bound_trace_id",
    "configure_tracing",
    "inject_headers",
    "job_payload_context",
    "trace_job",
    "tracing_enabled",
]

TRACE_KEY = "_traceparent"
"""The job payload key that carries the submitting request's trace context."""

_tracer = trace.get_tracer("qs_template")
_enabled = False


def tracing_enabled() -> bool:
    return _enabled


def configure_tracing(service_name: str, environment: str, endpoint: str) -> None:
    """Exports this process's spans to the OTLP/HTTP collector at ``endpoint``; an empty
    endpoint leaves tracing off. Call once, at start-up."""
    global _enabled
    if not endpoint or _enabled:
        return
    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import BatchSpanProcessor

    provider = TracerProvider(
        resource=Resource.create(
            {"service.name": service_name, "deployment.environment": environment}
        )
    )
    exporter = OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces")
    provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _enabled = True


@contextmanager
def bound_trace_id() -> Iterator[None]:
    """Binds the current span's trace id into the structured logs for the block (nothing
    when no span is being traced)."""
    context = trace.get_current_span().get_span_context()
    if not context.is_valid:
        yield
        return
    with structlog.contextvars.bound_contextvars(trace_id=format(context.trace_id, "032x")):
        yield


def inject_headers(headers: MutableMapping[str, str]) -> None:
    """Adds the current trace context (``traceparent``) to an outgoing call's headers."""
    propagate.inject(headers)


def job_payload_context() -> dict[str, str]:
    """The current trace context as payload entries for a job being submitted: empty unless
    a span is being recorded, so a service with tracing off stores exactly the payload it
    always did. Only a service that never compares a stored payload with a new request
    should add it (Lane B's idempotency checks do compare, so K1's ``submit`` leaves it to
    the caller)."""
    if not trace.get_current_span().is_recording():
        return {}
    carrier: dict[str, str] = {}
    propagate.inject(carrier)
    value = carrier.get("traceparent")
    return {TRACE_KEY: value} if value else {}


@contextmanager
def trace_job(kind: str, job_id: str, attempt: int, payload: Mapping[str, Any]) -> Iterator[Span]:
    """The span a worker runs a job's handler in, continuing the submitting request's trace."""
    carrier = {"traceparent": str(payload[TRACE_KEY])} if payload.get(TRACE_KEY) else {}
    parent = propagate.extract(carrier)
    with _tracer.start_as_current_span(
        f"job {kind}", context=parent, kind=SpanKind.CONSUMER
    ) as span:
        span.set_attribute("job.kind", kind)
        span.set_attribute("job.id", job_id)
        span.set_attribute("job.attempt", attempt)
        with bound_trace_id():
            try:
                yield span
            except BaseException as exc:
                span.set_status(Status(StatusCode.ERROR, f"{type(exc).__name__}: {exc}"))
                raise
