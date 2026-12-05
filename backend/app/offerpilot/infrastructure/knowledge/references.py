"""Stable public knowledge identity; no reverse private metadata is public."""

from hashlib import sha256

from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind


def public_reference_id(entry_id: str, locator: str) -> str:
    return "knowledge-" + sha256((entry_id + "\0" + locator).encode()).hexdigest()


def public_knowledge_ref(entry) -> EvidenceRef:
    identity = public_reference_id(entry.id, entry.locator)
    title = entry.title.strip()
    markers = ("参考内容：", "参考内容:", "参考答案：", "参考答案:", "reference content:", "reference content：", "reference answer:", "reference answer：")
    if not title or any(marker in title.lower() for marker in markers):
        title = "知识题"
    return EvidenceRef(identity, SourceKind.KNOWLEDGE, identity, "knowledge:" + identity[10:], "问题：" + title)
