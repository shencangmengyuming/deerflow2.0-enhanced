"""Public evidence projections; private retrieval content never becomes domain data."""

import re
from hashlib import sha256

from app.offerpilot.domain.interview.errors import grounding_error
from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind
from app.offerpilot.infrastructure.knowledge.references import public_knowledge_ref  # noqa: F401 - compatibility export

_MARKERS = ("参考内容：", "参考内容:", "参考答案：", "参考答案:", "reference content:", "reference content：", "reference answer:", "reference answer：")


def normalize_text(value: str) -> str:
    return "".join(c.lower() for c in value if c.isalnum())


def public_ref(ref: EvidenceRef) -> EvidenceRef:
    """Idempotent DTO guard, including snapshots predating public references."""
    if ref.kind != SourceKind.KNOWLEDGE:
        return ref
    if re.fullmatch(r"knowledge-[0-9a-f]{64}", ref.anchor_id) and ref.locator == "knowledge:" + ref.anchor_id[10:] and ref.quote.startswith("问题："):
        return ref
    digest = sha256((ref.source_id + "\0" + ref.anchor_id + "\0" + ref.locator).encode()).hexdigest()
    title = "知识题"
    for line in ref.quote.splitlines():
        match = re.match(r"^(?:问题|question)[：:]\s*(.+)$", line.strip(), flags=re.I)
        if match:
            title = match.group(1)
            for marker in _MARKERS:
                title = re.split(re.escape(marker), title, flags=re.I)[0]
            break
    return EvidenceRef("knowledge-" + digest, ref.kind, "knowledge-" + digest, "knowledge:" + digest, "问题：" + title)


def validate_narrative(values, private_contents=()) -> None:
    for value in values:
        folded = value.lower()
        if any(marker in folded for marker in _MARKERS):
            raise grounding_error("Interview narrative exposes private knowledge")
        normalized = normalize_text(value)
        for content in private_contents:
            for locator in re.findall(r"\n(?:来源|source)[：:]\s*([^\n]+)", content, flags=re.I):
                # Also protect configured parent directories, not only full files.
                parts = re.split(r"[/\\]", locator)
                prefixes = [locator, *("/".join(parts[:end]) for end in range(3, len(parts)))]
                for prefix in prefixes:
                    normalized_locator = normalize_text(prefix)
                    if normalized_locator and normalized_locator in normalized:
                        raise grounding_error("Interview narrative exposes private knowledge")
            # Go guard: whole reference or punctuation-delimited fragments >=6.
            positions = [content.lower().find(marker) for marker in _MARKERS if marker in content.lower()]
            if positions:
                reference = content[min(positions) :]
                reference = re.split(r"[：:]", reference, maxsplit=1)[-1]
                reference = re.split(r"\n(?:来源|source)[：:]", reference, flags=re.I)[0]
            else:
                reference = content
            fragments = [reference, *re.split(r"[\n" + re.escape(".,;:!?。；：！？") + r"]", reference)]
            for fragment in fragments:
                needle = normalize_text(fragment)
                if len(needle) >= 6 and needle in normalized:
                    raise grounding_error("Interview narrative exposes private knowledge")
            # PublicGeneratedText additionally blocks any copied 16-rune window.
            needle = normalize_text(reference)
            if any(needle[start : start + 16] in normalized for start in range(len(needle) - 15)):
                raise grounding_error("Interview narrative exposes private knowledge")


def repeats_question(text, history) -> bool:
    normalized = normalize_text(text)
    for previous in history[-6:]:
        prior = normalize_text(previous.text)
        if normalized == prior:
            return True
        shorter, longer = sorted((normalized, prior), key=len)
        if len(shorter) >= 12 and len(shorter) / len(longer) >= 0.85 and shorter in longer:
            return True
    return False
