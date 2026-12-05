"""Request-local progress. No API accepts arbitrary detail or private payloads."""

import asyncio
from contextvars import ContextVar
from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

_sink = ContextVar("interview_trace_sink", default=None)
_STAGES = {"request", "materials", "profile", "question", "assessment", "report", "policy", "persist", "planner"}


@dataclass(frozen=True)
class TraceEvent:
    id: str
    stage: str
    status: str
    duration_ms: int = 0
    count: int = 0
    failure: str = ""


class ExecutionTrace:
    def __init__(self, sink):
        self._sink = sink

    def __enter__(self):
        self._token = _sink.set(self._sink)
        return self

    def __exit__(self, *args):
        _sink.reset(self._token)


class span:
    def __init__(self, stage: str, count: int = 0, *, deadline: asyncio.Timeout | None = None):
        if stage not in _STAGES or type(count) is not int or count < 0:
            raise ValueError("Invalid trace metadata")
        self.stage, self.count, self.id = stage, count, uuid4().hex
        self.deadline = deadline

    def emit(self, status, duration=0, failure=""):
        sink = _sink.get()
        if sink:
            try:
                sink(TraceEvent(self.id, self.stage, status, duration, self.count, failure))
            except Exception:
                pass

    def __enter__(self):
        self.started = monotonic()
        self.emit("queued")
        self.emit("running")
        return self

    def __exit__(self, kind, error, traceback):
        canceled = isinstance(error, asyncio.CancelledError)
        timed_out = isinstance(error, TimeoutError) or (canceled and self.deadline is not None and self.deadline.expired())
        failure = "timeout" if timed_out else "canceled" if canceled else "unavailable" if error else ""
        self.emit("failed" if error else "completed", int((monotonic() - self.started) * 1000), failure)
