"""Локальная трассировка. Для обычного разбора SDK не нужен."""
from contextlib import contextmanager
import json


def json_line(span):
    # Не выводим Resource машины, события исключений, запросы и ответы.
    return json.dumps({
        "name": span.name,
        "trace_id": f"{span.context.trace_id:032x}",
        "span_id": f"{span.context.span_id:016x}",
        "parent": f"{span.parent.span_id:016x}" if span.parent else None,
        "duration_us": (span.end_time - span.start_time) // 1000,
        "attributes": dict(span.attributes),
    }, ensure_ascii=False) + "\n"


@contextmanager
def local_tracer(enabled):
    if not enabled:
        yield None
        return

    from opentelemetry.sdk.resources import Resource
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor
    from opentelemetry.sdk.trace.sampling import ALWAYS_ON

    provider = TracerProvider(resource=Resource({"service.name": "notes-review"}),
                              sampler=ALWAYS_ON)
    provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter(formatter=json_line)))
    try:
        yield provider.get_tracer("notes.m18")
    finally:
        provider.shutdown()


@contextmanager
def operation(tracer, name):
    metadata = {}
    if tracer is None:
        yield metadata
        return
    with tracer.start_as_current_span(name, record_exception=False) as span:
        try:
            yield metadata
        finally:
            span.set_attributes(metadata)
