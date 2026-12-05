"""Go-compatible interview transports sharing one bounded action executor."""

import asyncio
import json
from collections.abc import Callable
from datetime import UTC, datetime

from anyio import CancelScope
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import Field

from app.offerpilot.api.dependencies import OfferPilotServices, get_services
from app.offerpilot.api.errors import APIError, StrictRequestModel, read_json
from app.offerpilot.application.dto import AnswerRequest, ReportRequest, StartRequest
from app.offerpilot.domain.interview.errors import DomainError, validation_error
from app.offerpilot.interview.tracing import ExecutionTrace, TraceEvent, span

router = APIRouter()
_MAX_COMMAND_TASKS = 64
_LABELS = {
    "request": "Execute interview action",
    "materials": "Prepare interview evidence",
    "profile": "Build candidate profile",
    "question": "Generate interview question",
    "assessment": "Assess interview answer",
    "report": "Generate interview report",
    "policy": "Decide interview progression",
    "planner": "Plan interview coverage",
    "persist": "Persist interview state",
}


class _InterviewStreamingResponse(StreamingResponse):
    async def stream_response(self, send):
        try:
            await super().stream_response(send)
        finally:
            # ASGI 2.4 signals write failure rather than cancelling the iterator.
            # Close its queue waiter in either case, independently of the command.
            with CancelScope(shield=True):
                await self.body_iterator.aclose()


class ConfigInput(StrictRequestModel):
    focus: str = ""
    difficulty: str = ""
    questionCount: int = Field(default=0, ge=-9223372036854775808, le=9223372036854775807)
    language: str = ""
    feedbackMode: str = ""


class MaterialInput(StrictRequestModel):
    text: str = ""
    name: str = ""


class MaterialsInput(StrictRequestModel):
    jd: MaterialInput | str = ""
    resume: MaterialInput | str = ""


class AnswerInput(StrictRequestModel):
    text: str = ""
    inputMode: str = "text"
    durationMs: int = Field(default=0, ge=-9223372036854775808, le=9223372036854775807)


class InterviewPayload(StrictRequestModel):
    action: str = ""
    clientSessionId: str | None = None
    model: str | None = None
    config: ConfigInput = Field(default_factory=ConfigInput)
    materials: MaterialsInput = Field(default_factory=MaterialsInput)
    jd: str = ""
    resume: str = ""
    interviewId: str = ""
    questionId: str = ""
    clientAnswerId: str = ""
    answer: AnswerInput = Field(default_factory=AnswerInput)


def _failure(error: Exception) -> tuple[int, dict]:
    if isinstance(error, APIError):
        return error.status_code, error.payload()
    if isinstance(error, DomainError):
        value = error.to_dict()
        if value["code"] == "validation":
            value["code"] = "validation_error"
        if value["code"] == "internal":
            value["message"] = "Interview service failed"
        return error.http_status, {"error": value}
    return 500, {"error": {"code": "internal", "message": "Interview service failed", "retryable": True}}


def _limit(services: OfferPilotServices) -> int:
    return services.settings.offerpilot_max_interview_bytes if services.settings else 2 << 20


def _bounded(status: int, result: dict, services: OfferPilotServices) -> tuple[int, dict]:
    try:
        if len(_format_ndjson(result).encode()) <= _limit(services):
            return status, result
    except (TypeError, ValueError):
        pass
    return 500, {"error": {"code": "internal", "message": "Interview service returned an invalid response", "retryable": True}}


async def _read_payload(request, services) -> InterviewPayload:
    payload = await read_json(request, InterviewPayload, _limit(services))
    if payload.action == "start":
        config = payload.config
        for field, valid, message in (
            ("focus", {"", "project", "projects", "knowledge", "mixed"}, "must be mixed, knowledge, or projects"),
            ("difficulty", {"", "easy", "medium", "hard"}, "must be easy, medium, or hard"),
            ("feedbackMode", {"", "immediate", "deferred", "after_each", "report_only"}, "must be immediate or deferred"),
        ):
            if getattr(config, field) not in valid:
                raise validation_error("config." + field, message)
        if not 0 <= config.questionCount <= 20:
            raise validation_error("config.questionCount", "must be between 1 and 20")
    elif payload.action in {"answer", "report"}:
        fields = [("interviewId", payload.interviewId)]
        if payload.action == "answer":
            fields += [("questionId", payload.questionId), ("clientAnswerId", payload.clientAnswerId), ("answer.text", payload.answer.text)]
        for field, value in fields:
            if not value.strip():
                raise validation_error(field, "is required")
        if payload.action == "answer":
            if payload.answer.inputMode not in {"text", "voice"}:
                raise validation_error("answer.inputMode", "must be text or voice")
            if payload.answer.durationMs < 0:
                raise validation_error("answer.durationMs", "must not be negative")
    else:
        raise validation_error("action", "action must be start, answer, or report")
    return payload


async def execute_interview_action(payload: InterviewPayload, services: OfferPilotServices, trace_sink: Callable[[TraceEvent], None] | None = None, *, deadline: asyncio.Timeout | None = None) -> tuple[int, dict]:
    """The sole command/projection path for ordinary JSON and NDJSON requests."""
    try:
        with ExecutionTrace(trace_sink), span("request", deadline=deadline):
            use_cases = services.interview_use_cases
            if use_cases is None:
                raise APIError("unavailable", "Interview model is not configured", 503, True)
            if payload.action == "start":
                client = payload.clientSessionId or ""
                if not client.strip():
                    try:
                        client = services.session_store.create().id
                    except Exception:
                        raise APIError("session_create_failed", "Could not create interview session", 500, True) from None
                config = payload.config.model_dump()
                config.update(
                    focus=config["focus"] or "mixed",
                    difficulty=config["difficulty"] or "medium",
                    questionCount=config["questionCount"] or 6,
                    language=config["language"].strip() or "zh-CN",
                    feedbackMode=config["feedbackMode"] or "immediate",
                )
                materials = payload.materials.model_dump()
                if not materials["jd"] and not materials["resume"]:
                    materials = {"jd": payload.jd, "resume": payload.resume}
                response = await use_cases.start(StartRequest("start", client, payload.model, config, materials))
                result = {"interviewId": response.interview_id, "state": response.state, "profile": response.profile, "question": response.question, "progress": response.progress}
            elif payload.action == "answer":
                response = await use_cases.answer(AnswerRequest("answer", payload.interviewId, payload.questionId, payload.clientAnswerId, payload.answer.model_dump()))
                result = {"interviewId": response.interview_id, "state": response.state, "feedback": response.feedback, "nextQuestion": response.next_question, "progress": response.progress, "reportReady": response.report_ready}
            elif payload.action == "report":
                if not payload.interviewId.strip():
                    raise validation_error("interviewId", "Interview ID is required")
                result = (await use_cases.report(ReportRequest("report", payload.interviewId))).report
            else:
                raise validation_error("action", "action must be start, answer, or report")
            if len(_format_ndjson(result).encode()) > _limit(services):
                raise APIError("internal", "Interview service returned an invalid response", 500, True)
            return 200, result
    except Exception as error:
        return _bounded(*_failure(error), services)


def _collect(task: asyncio.Task, tasks: set) -> None:
    tasks.discard(task)
    if not task.cancelled():
        task.exception()


def _start_command(request: Request, payload: InterviewPayload, services: OfferPilotServices, sink=None) -> asyncio.Task:
    tasks = request.app.state.interview_tasks
    if getattr(request.app.state, "interview_closing", False) or len(tasks) >= _MAX_COMMAND_TASKS:
        raise APIError("unavailable", "Interview service is busy", 503, True)

    async def run():
        try:
            timeout = services.settings.offerpilot_interview_timeout if services.settings else 300
            async with asyncio.timeout(timeout) as deadline:
                return await execute_interview_action(payload, services, sink, deadline=deadline)
        except Exception as error:
            return _failure(error)

    task = asyncio.create_task(run(), name="offerpilot-interview-command")
    tasks.add(task)
    task.add_done_callback(lambda completed: _collect(completed, tasks))
    return task


@router.post("/interview")
@router.post("/v1/interview")
async def handle_interview(request: Request, services: OfferPilotServices = Depends(get_services)) -> JSONResponse:
    try:
        payload = await _read_payload(request, services)
        status, result = await asyncio.shield(_start_command(request, payload, services))
    except Exception as error:
        status, result = _failure(error)
    return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})


def _wire_trace(event: TraceEvent) -> dict:
    if event.stage not in _LABELS or event.status not in {"queued", "running", "completed", "failed"}:
        raise ValueError("Invalid trace metadata")
    if len(event.id) != 32 or any(char not in "0123456789abcdef" for char in event.id):
        raise ValueError("Invalid trace ID")
    result = {"id": event.id, "stage": event.stage, "label": _LABELS[event.stage], "status": event.status, "at": datetime.now(UTC).isoformat().replace("+00:00", "Z")}
    if type(event.duration_ms) is int and event.duration_ms > 0:
        result["durationMs"] = event.duration_ms
    if event.failure in {"timeout", "canceled", "unavailable"}:
        result["detail"] = event.failure
    elif type(event.count) is int and event.count > 0:
        result["detail"] = f"count={event.count}"
    return result


@router.post("/interview/stream")
async def handle_interview_stream(request: Request, services: OfferPilotServices = Depends(get_services)) -> StreamingResponse:
    events: asyncio.Queue[dict] = asyncio.Queue(maxsize=64)
    stream_open = True

    def sink(event):
        if stream_open:
            try:
                events.put_nowait(_wire_trace(event))
            except (asyncio.QueueFull, ValueError):
                pass

    try:
        payload = await _read_payload(request, services)
        command = _start_command(request, payload, services, sink)
        captured = None
    except Exception as error:
        command = None
        captured = _failure(error)

    async def generate():
        nonlocal stream_open
        waiter = None
        try:
            if command is not None:
                while not command.done():
                    waiter = asyncio.create_task(events.get())
                    done, _ = await asyncio.wait({waiter, command}, return_when=asyncio.FIRST_COMPLETED)
                    if waiter in done:
                        yield _format_ndjson({"type": "trace", "trace": waiter.result()})
                    else:
                        waiter.cancel()
                        await asyncio.gather(waiter, return_exceptions=True)
                    waiter = None
                status, result = command.result()
                while not events.empty():
                    yield _format_ndjson({"type": "trace", "trace": events.get_nowait()})
            else:
                status, result = captured
            yield _format_ndjson({"type": "result", "status": status, "data": result})
        finally:
            stream_open = False
            if waiter is not None:
                waiter.cancel()
                with CancelScope(shield=True):
                    await asyncio.gather(waiter, return_exceptions=True)

    return _InterviewStreamingResponse(generate(), media_type="application/x-ndjson; charset=utf-8", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _format_ndjson(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + "\n"


async def _recovery(services, method, interview_id, **kwargs):
    try:
        if services.interview_use_cases is None:
            raise APIError("unavailable", "Interview model is not configured", 503, True)
        result = await getattr(services.interview_use_cases, method)(interview_id, **kwargs)
        if len(_format_ndjson(result).encode()) > _limit(services):
            raise APIError("internal", "Interview service returned an invalid response", 500, True)
        return JSONResponse(result, headers={"Cache-Control": "no-store"})
    except Exception as error:
        status, result = _bounded(*_failure(error), services)
        return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})


@router.get("/v1/interviews/{interview_id}")
async def get_interview_snapshot(interview_id: str, services: OfferPilotServices = Depends(get_services)):
    return await _recovery(services, "snapshot", interview_id)


@router.get("/v1/interviews/{interview_id}/review")
async def get_interview_review(interview_id: str, services: OfferPilotServices = Depends(get_services)):
    return await _recovery(services, "review", interview_id)


@router.get("/v1/interviews/{interview_id}/events")
async def get_interview_events(interview_id: str, request: Request, services: OfferPilotServices = Depends(get_services)):
    try:
        values = {}
        for key, default in (("after", 0), ("limit", 100)):
            raw = request.query_params.get(key, "").strip()
            try:
                if raw and (not raw.isascii() or not raw.lstrip("+").isdigit()):
                    raise ValueError
                values[key] = int(raw) if raw else default
            except ValueError:
                raise validation_error(key, f"{key} must be a non-negative integer") from None
        return await _recovery(services, "events", interview_id, **values)
    except DomainError as error:
        status, result = _failure(error)
        return JSONResponse(result, status_code=status, headers={"Cache-Control": "no-store"})
