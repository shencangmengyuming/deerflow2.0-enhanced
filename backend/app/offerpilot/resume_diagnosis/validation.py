"""Deterministic Go request and semantic output validation."""

import json

from app.offerpilot.api.errors import APIError

from .schemas import ResumeDiagnosisRequest, ResumeDiagnosisResult

MAX_IMAGE_BYTES = 3 << 20


def validate_request(request: ResumeDiagnosisRequest) -> ResumeDiagnosisRequest:
    content = request.content.strip()
    if not content:
        raise APIError("validation_error", "resume content is required", 400, False, "content")
    if len(request.images) > 3:
        raise APIError("too_many_images", "at most three resume page images are allowed", 400, False, "images")
    for image in request.images:
        # Go checks URL bytes and prefixes, not decoded base64 or pixel data.
        if len(image.encode("utf-8")) > MAX_IMAGE_BYTES or not image.startswith(("data:image/jpeg;base64,", "data:image/png;base64,")):
            raise APIError("invalid_image", "resume images must be bounded JPEG or PNG data URLs", 400, False, "images")
    return request.model_copy(update={"content": content})


def _phrases(label: str, values: list[str], minimum: int, maximum: int) -> str | None:
    if not minimum <= len(values) <= maximum:
        return f"{label} must contain {minimum}-{maximum} items"
    if any(len(value.strip()) < 4 for value in values):
        return f"{label} contains a fragment"
    return None


def validate_result(result: ResumeDiagnosisResult, request: ResumeDiagnosisRequest) -> str | None:
    """Return the first Go validation reason; never log private section names."""
    if not 0 <= result.overall_score <= 100:
        return "overallScore must be between 0 and 100"
    minimum = 4 if len(request.content) >= 1500 else 2
    if not minimum <= len(result.diagnosis) <= 9:
        return f"diagnosis must contain {minimum}-9 semantic sections"
    for label, values, low, high in (("strengths", result.strengths, 2, 6), ("risks", result.risks, 1, 6)):
        if reason := _phrases(label, values, low, high):
            return reason
    if len(result.summary.strip()) < 20:
        return "summary is too short"
    seen = set()
    for section in result.diagnosis:
        name = section.section.strip()
        quoted = json.dumps(name, ensure_ascii=False)
        if len(name) < 2:
            return "section name is missing"
        if name in seen:
            return f"duplicate section {quoted}"
        seen.add(name)
        if not 1 <= section.score <= 10:
            return f"section {quoted} score must be between 1 and 10"
        if reason := _phrases("section evidence", section.evidence, 1, 4):
            return reason
        if len(section.issues) > 4:
            return "section issues must contain at most four items"
        if reason := _phrases("section suggestions", section.suggestions, 1, 4):
            return reason
        if len(section.rewrite.strip()) < 20:
            return f"section {quoted} rewrite is too short"
    if request.images:
        if result.mode != "multimodal" or not 1 <= result.layout.score <= 10:
            return "multimodal diagnosis requires a 1-10 layout score"
    elif result.mode != "text_only" or result.layout.score != 0:
        return "text-only diagnosis must report mode=text_only and layout.score=0"
    if not result.layout.summary.strip():
        return "layout summary is required"
    return None
