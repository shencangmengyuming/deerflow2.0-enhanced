"""Server-owned identifiers independent of model output and source content."""

from uuid import uuid4


class IDGenerator:
    def new_id(self, prefix: str) -> str:
        return f"{prefix}-{uuid4().hex}"
