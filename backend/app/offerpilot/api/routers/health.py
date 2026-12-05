"""Health check router."""

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.offerpilot.api.dependencies import OfferPilotServices, get_services

router = APIRouter()

VERSION = "0.4.2"


@router.get("/health")
async def health(services: OfferPilotServices = Depends(get_services)):
    """Health check endpoint."""
    ready = services.ready

    return {
        "status": "ok",
        "service": "offerpilot-python",
        "version": VERSION,
        "live": True,
        "ready": ready,
        "readiness": "ready" if ready else "not_ready",
        "harness": "ready" if ready else "not_ready",
        "modelConfigured": services.model_gateway is not None,
        "speechConfigured": services.speech_service is not None,
        "crawlerConfigured": services.crawler is not None,
        "matcherConfigured": services.matcher is not None,
        "resumeDiagnosticianConfigured": services.resume_diagnostician is not None,
        "knowledgeEntries": len(services.knowledge_index) if services.knowledge_index is not None else 0,
    }


@router.get("/health/live")
async def liveness():
    """Liveness probe."""
    return {
        "status": "live",
        "service": "offerpilot-python",
        "version": VERSION,
        "live": True,
    }


@router.get("/health/ready")
async def readiness(services: OfferPilotServices = Depends(get_services)):
    """Readiness probe."""
    ready = services.ready
    return JSONResponse(
        status_code=200 if ready else 503,
        content={
            "status": "ready" if ready else "not_ready",
            "service": "offerpilot-python",
            "version": VERSION,
            "ready": ready,
        },
    )
