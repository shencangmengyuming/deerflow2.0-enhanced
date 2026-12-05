"""Real OfferPilot chat orchestration over the shared model gateway."""

from .schemas import ChatRequest
from .service import ChatService

__all__ = ["ChatRequest", "ChatService"]
