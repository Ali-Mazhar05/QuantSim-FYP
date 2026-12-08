"""Tracing (NFR-OBS-001, A20/I2-68): one trace follows a request into the jobs it queues and
the service calls they make. Spans go to an in-memory exporter, so nothing leaves the test."""

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest
from fastapi import APIRouter
from opentelemetry import propagate, trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import SpanKind
from pydantic import SecretStr

from qs_template import create_app, tracing
from qs_template.config import ServiceSettings
from qs_template.service_client import ServiceClient, StaticServiceToken
from qs_template.tracing import (
    TRACE_KEY,
    bound_trace_id,
    inject_headers,
    job_payload_context,
    trace_job,
)

PARENT = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"
TRACE_ID = int("0af7651916cd43dd8448eb211c80319c", 16)

_exporter = InMemorySpanExporter()
_provider = TracerProvider()
_provider.add_span_processor(SimpleSpanProcessor(_exporter))
# Once per process: OpenTelemetry refuses to replace a provider already set
trace.set_tracer_provider(_provider)


@pytest.fixture(autouse=True)
def spans() -> Iterator[InMemorySpanExporter]:
    _exporter.clear()
    yield _exporter
    _exporter.clear()


@contextmanager
def _request(traceparent: str) -> Iterator[None]:
    """A server span as FastAPI starts one for a request carrying ``traceparent``."""
    parent = propagate.extract({"traceparent": traceparent})
    with trace.get_tracer("test").start_as_current_span(
        "POST /api/runs", context=parent, kind=SpanKind.SERVER
    ):
        yield


def test_calls_and_jobs_made_during_a_request_carry_its_trace(
    spans: InMemorySpanExporter,
) -> None:
    with _request(PARENT):
        headers: dict[str, str] = {}
        inject_headers(headers)
        payload = {"portfolio_id": "p", **job_payload_context()}
    assert headers["traceparent"].split("-")[1] == format(TRACE_ID, "032x")
    assert payload[TRACE_KEY] == headers["traceparent"]

    # The worker, later and elsewhere, runs the job inside the same trace
    with trace_job("engine.run", str(uuid.uuid4()), 1, payload):
        feed_headers: dict[str, str] = {}
        inject_headers(feed_headers)
    job_span = next(s for s in spans.get_finished_spans() if s.name == "job engine.run")
    assert job_span.kind is SpanKind.CONSUMER
    assert job_span.context.trace_id == TRACE_ID
    assert feed_headers["traceparent"].split("-")[1] == format(TRACE_ID, "032x")


def test_without_a_trace_a_job_starts_its_own(spans: InMemorySpanExporter) -> None:
    assert job_payload_context() == {}
    with trace_job("engine.run", "j", 1, {"portfolio_id": "p"}):
        pass
    (span,) = spans.get_finished_spans()
    assert span.parent is None


def test_a_failed_job_marks_its_span(spans: InMemorySpanExporter) -> None:
    with pytest.raises(RuntimeError), trace_job("engine.run", "j", 1, {}):
        raise RuntimeError("feed down")
    (span,) = spans.get_finished_spans()
    assert not span.status.is_ok
    assert "feed down" in (span.status.description or "")


def test_tracing_stays_off_without_an_endpoint() -> None:
    tracing.configure_tracing("svc", "local", "")
    assert tracing.tracing_enabled() is False


async def test_the_app_traces_each_request_under_its_route(spans: InMemorySpanExporter) -> None:
    router = APIRouter()

    @router.get("/items/{item_id}")
    async def item(item_id: str) -> dict[str, str]:
        return {"id": item_id}

    settings = ServiceSettings(
        service_name="svc", database_url=SecretStr("postgresql+asyncpg://u:p@localhost/svc")
    )
    app = create_app(settings, routers=[router])
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://svc"
    ) as http:
        response = await http.get("/api/svc/items/7", headers={"traceparent": PARENT})
    assert response.status_code == 200
    (server,) = [s for s in spans.get_finished_spans() if s.kind is SpanKind.SERVER]
    assert server.name.endswith("/items/{item_id}")
    assert server.context.trace_id == TRACE_ID
    assert server.parent is not None and server.parent.span_id == int("b7ad6b7169203331", 16)


def test_the_trace_id_is_bound_into_the_logs_only_inside_a_span() -> None:
    import structlog

    with bound_trace_id():
        assert "trace_id" not in structlog.contextvars.get_contextvars()
    with _request(PARENT), bound_trace_id():
        bound = structlog.contextvars.get_contextvars()["trace_id"]
        assert bound == format(TRACE_ID, "032x")
    assert "trace_id" not in structlog.contextvars.get_contextvars()


async def test_a_service_call_carries_the_trace_to_the_callee() -> None:
    sent: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json={})

    client = ServiceClient(
        "http://market:8000",
        caller="trading",
        tokens=StaticServiceToken(SecretStr("dev-service-token-" + "x" * 32), environment="dev"),
        transport=httpx.MockTransport(handler),
    )
    with _request(PARENT):
        await client.get_json("/api/market/replay-sessions/1")
    await client.close()
    assert sent[0].headers["traceparent"].split("-")[1] == format(TRACE_ID, "032x")
