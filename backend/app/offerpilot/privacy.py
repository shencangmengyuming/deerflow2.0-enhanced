"""Fail closed before SDK diagnostics can observe private provider traffic."""

import logging

_PROVIDERS = ("openai", "httpx", "httpcore", "websockets", "aiohttp")


def assert_private_transport() -> None:
    names = set(_PROVIDERS) | {name for name in logging.Logger.manager.loggerDict if name.startswith(tuple(prefix + "." for prefix in _PROVIDERS))}
    if any(logging.getLogger(name).isEnabledFor(logging.DEBUG) for name in names):
        raise RuntimeError("Private transport diagnostics must be disabled")


def configure_runtime_logging() -> None:
    from app.offerpilot.api.middleware.middleware import SafeJSONFormatter

    handler = logging.StreamHandler()
    handler.setFormatter(SafeJSONFormatter())
    logging.basicConfig(level=logging.INFO, handlers=[handler], force=True)
    # Default SDK logs include request URLs; request metadata is emitted by our boundary.
    for name in (*_PROVIDERS, "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)
    logging.getLogger("uvicorn.access").disabled = True
