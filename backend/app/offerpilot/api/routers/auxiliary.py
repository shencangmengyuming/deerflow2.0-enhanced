"""Auxiliary service routers: crawler, matcher, diagnostician."""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, Request

from app.offerpilot.api.dependencies import OfferPilotServices, get_services
from app.offerpilot.api.errors import APIError, read_json
from app.offerpilot.crawler import CrawlRequest
from app.offerpilot.crawler.security import BlockedURLError, InvalidURLError, NoContentError, PageTooLargeError
from app.offerpilot.job_match import MatchRequest
from app.offerpilot.resume_diagnosis import ResumeDiagnosisRequest
from app.offerpilot.resume_diagnosis.validation import validate_request

router = APIRouter()


@router.post("/crawl")
@router.post("/v1/crawl")
async def handle_crawl(
    request: Request,
    services: OfferPilotServices = Depends(get_services),
) -> dict[str, object]:
    """Bound input and preserve the Go crawler result/error envelope."""
    if services.crawler is None:
        raise APIError("crawler_unavailable", "Web crawler Agent is not configured", 503, True)
    body = await read_json(request, CrawlRequest, services.settings.offerpilot_max_json_bytes)
    body = body.model_copy(update={"url": body.url.strip()})
    if not body.url:
        raise APIError("validation_error", "url is required", 400, False, "url")
    if len(body.url) > 4096:
        raise APIError("url_too_large", "url is too long", 413, False, "url")
    try:
        result = await services.crawler.crawl(body)
    except InvalidURLError:
        raise APIError("invalid_url", "URL must be a public HTTP or HTTPS address", 400, False, "url") from None
    except BlockedURLError:
        raise APIError("url_not_allowed", "Private, loopback, link-local, and reserved URLs are not allowed", 400, False, "url") from None
    except PageTooLargeError:
        raise APIError("page_too_large", "Web page exceeds the crawler response limit", 413, False) from None
    except NoContentError:
        raise APIError("page_content_missing", "No useful page content was found", 422, False) from None
    except asyncio.CancelledError:
        raise APIError("crawl_canceled", "Web crawl was canceled", 408, True) from None
    except TimeoutError:
        raise APIError("crawl_timeout", "Web crawl timed out", 408, True) from None
    except Exception:
        raise APIError("crawl_failed", "Could not fetch the requested web page", 502, True) from None
    return result.to_wire()


@router.post("/match")
@router.post("/v1/match")
async def handle_match(
    request: Request,
    services: OfferPilotServices = Depends(get_services),
) -> dict[str, Any]:
    """Bound private materials before calling the authoritative matcher."""
    if services.matcher is None:
        raise APIError("matcher_unavailable", "Resume matcher Agent is not configured", 503, True)
    body = await read_json(request, MatchRequest, services.settings.offerpilot_max_interview_bytes)
    body = body.model_copy(update={"jd": body.jd.strip(), "resume": body.resume.strip()})
    if not body.jd or not body.resume:
        raise APIError("validation_error", "jd and resume are required", 400, False)
    try:
        result = await services.matcher.match(body)
    except Exception:
        raise APIError("matching_failed", "Semantic matching is temporarily unavailable", 503, True) from None
    return result.model_dump(by_alias=True)


@router.post("/resume/diagnose")
@router.post("/v1/resume/diagnose")
async def handle_resume_diagnose(
    request: Request,
    services: OfferPilotServices = Depends(get_services),
) -> dict[str, Any]:
    """Bound and validate Go transport input before invoking the real service."""
    if services.resume_diagnostician is None:
        raise APIError("resume_diagnostician_unavailable", "Resume diagnostician Agent is not configured", 503, True)
    body = validate_request(await read_json(request, ResumeDiagnosisRequest, services.settings.offerpilot_max_resume_diagnosis_bytes))
    try:
        result = await services.resume_diagnostician.diagnose(body)
    except Exception:
        raise APIError("resume_diagnosis_failed", "Multimodal resume diagnosis is temporarily unavailable", 503, True) from None
    return result.model_dump(by_alias=True)
