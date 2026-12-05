"""Strict Go-compatible chat input and compact UTF-8 SSE framing."""

import json

from app.offerpilot.api.errors import StrictRequestModel


class ChatRequest(StrictRequestModel):
    message: str = ""
    sessionId: str = ""
    model: str = ""


def sse_event(event: dict[str, object]) -> str:
    return "data: " + json.dumps(event, ensure_ascii=False, separators=(",", ":")) + "\n\n"
