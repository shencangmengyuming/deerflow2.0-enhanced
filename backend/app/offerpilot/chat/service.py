"""Session history and streaming orchestration, without provider construction."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import aclosing

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.offerpilot.api.errors import APIError
from app.offerpilot.domain.session.memory import ChatMemory
from app.offerpilot.domain.session.store import SessionStore
from app.offerpilot.model_gateway import ModelNotFoundError, ModelOutputInvalidError, ModelUnavailableError, OfferPilotModelGateway

from .schemas import ChatRequest, sse_event

SYSTEM_PROMPT = "你是 OfferPilot，一名严谨的 AI Agent / LLM 工程面试教练。基于用户实际提供的问题和材料作答；区分事实、候选人陈述与推断，不编造简历经历。诊断回答时关注原理、个人职责、量化口径、方案取舍和边界条件，并给出可执行改进。"


class ChatService:
    def __init__(self, gateway: OfferPilotModelGateway, sessions: SessionStore, memory: ChatMemory):
        self._gateway = gateway
        self._sessions = sessions
        self._memory = memory

    def stream(self, request: ChatRequest, *, stopped: asyncio.Event | None = None) -> AsyncIterator[str]:
        """Prepare local state before HTTP starts; own downstream stream cleanup."""
        try:
            session = self._sessions.get(request.sessionId)
            if session is None:
                session = self._sessions.create(request.sessionId)
        except Exception:
            raise APIError("session_create_failed", "Could not create session", 500, True) from None

        self._memory.add(session.id, "user", request.message.strip())
        messages = [SystemMessage(content=SYSTEM_PROMPT)]
        history = [item for item in self._memory.get_messages(session.id) if item.role in {"user", "assistant"}][-40:]
        for item in history:
            messages.append(HumanMessage(content=item.content) if item.role == "user" else AIMessage(content=item.content))

        async def generate() -> AsyncIterator[str]:
            yield sse_event({"type": "session", "sessionId": session.id})
            assistant = []
            input_tokens = output_tokens = 0
            try:
                async with aclosing(self._gateway.stream_chat(messages, model_name=request.model if request.model.strip() else None)) as stream:
                    async for delta in stream:
                        if stopped is not None and stopped.is_set():
                            raise asyncio.CancelledError()
                        if delta.usage is not None:
                            input_tokens += delta.usage.input_tokens
                            output_tokens += delta.usage.output_tokens
                        if delta.thinking:
                            yield sse_event({"type": "thinking_delta", "content": delta.thinking})
                        if delta.text:
                            assistant.append(delta.text)
                            yield sse_event({"type": "text_delta", "content": delta.text})
                text = "".join(assistant)
                if stopped is not None and stopped.is_set():
                    raise asyncio.CancelledError()
                if not text.strip():
                    raise ModelOutputInvalidError()
                self._memory.add(session.id, "assistant", text)
            except ModelNotFoundError:
                yield sse_event({"type": "error", "message": "Model alias is not configured"})
            except ModelOutputInvalidError:
                yield sse_event({"type": "error", "message": "Model output is invalid"})
            except Exception:
                yield sse_event({"type": "error", "message": str(ModelUnavailableError())})
            else:
                yield sse_event({"type": "done", "usage": {"inputTokens": input_tokens, "outputTokens": output_tokens}})
            yield "data: [DONE]\n\n"

        return generate()
