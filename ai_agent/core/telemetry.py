"""Write local events and optionally export OpenTelemetry spans via OTLP/HTTP."""

import json
from contextlib import contextmanager
from http.client import HTTPException
from time import time
from urllib.request import Request, urlopen
from uuid import uuid4


class Trace:
    def __init__(self, store, job, endpoint):
        self.store = store
        self.job = job
        self.endpoint = endpoint
        self.spans = []
        self.root = uuid4().hex[:16] if endpoint else None

    def phase(self, kind, started):
        self.store.record(self.job["trace"], {"kind": kind, "job": self.job["id"], "time": started})

    @contextmanager
    def model_switch(self, model):
        started = time()
        self.phase("model_switch_started", started)
        error = None
        try:
            yield
        except Exception as exc:
            error = type(exc).__name__
            raise
        finally:
            self.record("model_switch", started, model=model, error=error)

    def record(self, kind, started, **fields):
        ended = time()
        self.store.record(self.job["trace"], {
            "kind": kind, "job": self.job["id"], "time": started,
            "duration_ms": round((ended - started) * 1000), **fields,
        })
        if self.root is None:
            return
        span = {
            "traceId": self.job["trace"],
            "spanId": self.root if kind == "task" else uuid4().hex[:16],
            "name": kind,
            "startTimeUnixNano": str(int(started * 1e9)),
            "endTimeUnixNano": str(int(ended * 1e9)),
            "status": {"code": 2 if fields.get("error") else 1},
            "attributes": [
                {"key": key, "value": {"stringValue": str(value)}}
                for key, value in fields.items() if value is not None
            ],
        }
        if kind != "task":
            span["parentSpanId"] = self.root
        self.spans.append(span)

    def export(self):
        if not self.endpoint:
            return
        payload = {"resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "ai-agent"}}]},
            "scopeSpans": [{"scope": {"name": "ai_agent"}, "spans": self.spans}],
        }]}
        try:
            request = Request(self.endpoint, json.dumps(payload).encode(), {"Content-Type": "application/json"})
            with urlopen(request, timeout=3):
                pass
        except (OSError, ValueError, HTTPException) as exc:
            self.store.record(self.job["trace"], {"kind": "otlp_error", "error": type(exc).__name__})
