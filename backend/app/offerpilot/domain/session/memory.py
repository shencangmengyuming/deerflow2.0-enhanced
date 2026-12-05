"""Chat memory for session history."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime


@dataclass
class Message:
    """Chat message."""

    role: str  # "user" | "assistant" | "system"
    content: str
    timestamp: datetime


class ChatMemory:
    """In-memory chat history with size limit."""

    def __init__(self, max_messages: int = 40):
        self.max_messages = max_messages
        self._histories: dict[str, deque[Message]] = {}

    def add(self, session_id: str, role: str, content: str) -> None:
        """Add message to history."""
        if session_id not in self._histories:
            self._histories[session_id] = deque(maxlen=self.max_messages)

        message = Message(
            role=role,
            content=content,
            timestamp=datetime.utcnow(),
        )
        self._histories[session_id].append(message)

    def get_messages(self, session_id: str) -> list[Message]:
        """Get message history for session."""
        if session_id not in self._histories:
            return []
        return list(self._histories[session_id])

    def clear(self, session_id: str) -> None:
        """Clear history for session."""
        if session_id in self._histories:
            del self._histories[session_id]
