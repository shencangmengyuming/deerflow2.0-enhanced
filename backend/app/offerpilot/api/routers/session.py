"""Go-compatible session creation and real streamed chat."""

import asyncio

from anyio import CancelScope
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from app.offerpilot.api.dependencies import OfferPilotServices, get_services
from app.offerpilot.api.errors import APIError, read_json
from app.offerpilot.chat import ChatRequest

router = APIRouter()

# Allow naturally finishing provider finalizers to drain before requesting one
# cancellation of a still-active read. Adapters must make cancellation cleanup
# safe; AsyncIterator does not expose a provider's internal finalizer state.
CHAT_STREAM_DRAIN_SECONDS = 0.25


class _ChatStreamingResponse(StreamingResponse):
    def __init__(self, *args, stopped: asyncio.Event | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self._stopped = stopped if stopped is not None else asyncio.Event()

    async def stream_response(self, send):
        async def connected_send(message):
            if self._stopped.is_set():
                raise asyncio.CancelledError()
            await send(message)

        async def produce():
            try:
                await super(_ChatStreamingResponse, self).stream_response(connected_send)
            finally:
                await self.body_iterator.aclose()

        # Keep provider iteration outside AnyIO's repeatedly cancelling scope.
        # One explicit task cancellation lets awaited provider cleanup finish.
        producer = asyncio.create_task(produce())
        try:
            await asyncio.shield(producer)
        finally:
            with CancelScope(shield=True):
                self._stopped.set()
                if not producer.done():
                    await asyncio.wait({producer}, timeout=CHAT_STREAM_DRAIN_SECONDS)
                if not producer.done():
                    producer.cancel()
                try:
                    await producer
                except asyncio.CancelledError:
                    pass


@router.post("/session")
async def create_session(services: OfferPilotServices = Depends(get_services)):
    try:
        session = services.session_store.create()
    except Exception:
        raise APIError("session_create_failed", "Could not create session", 500, True) from None
    return {"sessionId": session.id}


@router.post("/chat")
async def handle_chat(request: Request, services: OfferPilotServices = Depends(get_services)):
    if services.chat_service is None:
        raise APIError("chat_unavailable", "Text model is not configured", 503, True)
    settings = services.settings
    body = await read_json(request, ChatRequest, settings.offerpilot_max_json_bytes)
    body.message = body.message.strip()
    if not body.message:
        raise APIError("validation", "message is required", 400, False, "message")
    limit = settings.offerpilot_max_message_chars
    if len(body.message) > limit:
        raise APIError("message_too_large", f"message exceeds {limit} characters", 413, False, "message")
    stopped = asyncio.Event()
    return _ChatStreamingResponse(
        services.chat_service.stream(body, stopped=stopped),
        stopped=stopped,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )
