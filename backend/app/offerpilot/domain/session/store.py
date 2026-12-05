"""In-memory session store."""

import secrets
from datetime import datetime


class SessionData:
    """Session data."""

    def __init__(self, session_id: str):
        self.id = session_id
        self.created_at = datetime.utcnow()
        self.last_accessed = datetime.utcnow()


class SessionStore:
    """In-memory session store."""

    def __init__(self):
        self._sessions: dict[str, SessionData] = {}

    def create(self, session_id: str | None = None) -> SessionData:
        """Create new session."""
        session_id = (session_id or "").strip() or self._generate_id()
        if session_id in self._sessions:
            raise ValueError("Session ID already exists")

        session = SessionData(session_id)
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> SessionData | None:
        """Get session by ID."""
        session = self._sessions.get(session_id)
        if session:
            session.last_accessed = datetime.utcnow()
        return session

    def _generate_id(self) -> str:
        """Generate unique session ID."""
        return f"sess_{secrets.token_hex(16)}"
