#!/usr/bin/env python3
"""OfferPilot API server entry point."""

import logging

import uvicorn

from app.offerpilot.config.settings import get_settings

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

logger = logging.getLogger(__name__)


def main():
    """Run OfferPilot API server."""
    try:
        settings = get_settings()
    except Exception:
        raise RuntimeError("OfferPilot settings configuration failed") from None

    logger.info("=" * 60)
    logger.info("OfferPilot Python Backend")
    logger.info("=" * 60)
    logger.info(f"Host: {settings.offerpilot_host}")
    logger.info(f"Port: {settings.offerpilot_port}")
    logger.info("=" * 60)

    uvicorn.run(
        "app.offerpilot.api.app:app",
        host=settings.offerpilot_host,
        port=settings.offerpilot_port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    main()
