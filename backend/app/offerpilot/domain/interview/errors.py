"""Domain errors and error codes."""

from enum import Enum


class ErrorCode(str, Enum):
    """Domain error codes matching Go backend."""

    VALIDATION = "validation"
    NOT_FOUND = "not_found"
    CONFLICT = "conflict"
    INVALID_STATE = "invalid_state"
    GROUNDING = "grounding"
    UNAVAILABLE = "unavailable"
    INTERNAL = "internal"


class DomainError(Exception):
    """Base domain error."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        field: str | None = None,
        cause: Exception | None = None,
    ):
        self.code = code
        self.message = message
        self.field = field
        self.cause = cause
        super().__init__(message)

    @property
    def http_status(self) -> int:
        """Map error code to HTTP status code."""
        status_map = {
            ErrorCode.VALIDATION: 400,
            ErrorCode.NOT_FOUND: 404,
            ErrorCode.CONFLICT: 409,
            ErrorCode.INVALID_STATE: 409,
            ErrorCode.GROUNDING: 422,
            ErrorCode.UNAVAILABLE: 503,
            ErrorCode.INTERNAL: 500,
        }
        return status_map.get(self.code, 500)

    @property
    def retryable(self) -> bool:
        """Whether error is retryable."""
        return self.code in (ErrorCode.CONFLICT, ErrorCode.UNAVAILABLE, ErrorCode.INTERNAL)

    def to_dict(self) -> dict:
        """Convert to error response dict."""
        result = {
            "code": self.code.value,
            "message": self.message,
            "retryable": self.retryable,
        }
        if self.field:
            result["field"] = self.field
        return result


def validation_error(field: str, message: str) -> DomainError:
    """Create validation error."""
    return DomainError(ErrorCode.VALIDATION, message, field)


def not_found_error(message: str) -> DomainError:
    """Create not found error."""
    return DomainError(ErrorCode.NOT_FOUND, message)


def conflict_error(message: str, cause: Exception | None = None) -> DomainError:
    """Create conflict error."""
    return DomainError(ErrorCode.CONFLICT, message, cause=cause)


def invalid_state_error(message: str) -> DomainError:
    """Create invalid state error."""
    return DomainError(ErrorCode.INVALID_STATE, message)


def grounding_error(message: str) -> DomainError:
    """Create grounding error."""
    return DomainError(ErrorCode.GROUNDING, message)


def unavailable_error(message: str, cause: Exception | None = None) -> DomainError:
    """Create unavailable error."""
    return DomainError(ErrorCode.UNAVAILABLE, message, cause=cause)


def internal_error(message: str, cause: Exception | None = None) -> DomainError:
    """Create internal error."""
    return DomainError(ErrorCode.INTERNAL, message, cause=cause)
