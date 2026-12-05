"""Bounded interview context to deterministic BM25 knowledge evidence."""

from dataclasses import dataclass

from app.offerpilot.domain.shared.types import EvidenceRef, SourceKind

from .index import KnowledgeIndex
from .references import public_knowledge_ref


@dataclass(frozen=True)
class KnowledgeQuery:
    objective: str = ""
    question: str = ""
    previous_gaps: tuple[str, ...] = ()
    jd: str = ""
    resume: str = ""
    focus: str = ""


@dataclass(frozen=True)
class KnowledgeEvidence:
    id: str
    title: str
    content: str
    locator: str
    quote: str
    source: str = "knowledge"
    private_body: str = ""

    @property
    def evidence_ref(self) -> EvidenceRef:
        return EvidenceRef(source_id=self.id, kind=SourceKind.KNOWLEDGE, anchor_id=self.id, locator=self.locator, quote=self.quote)


class InterviewKnowledgeRetriever:
    def __init__(self, index: KnowledgeIndex) -> None:
        if index is None:
            raise ValueError("Knowledge index is required")
        self._index = index

    @staticmethod
    def _evidence(entry) -> KnowledgeEvidence:
        return KnowledgeEvidence(
            id=entry.id, title=entry.question, content=f"知识主题：{entry.title}\n问题：{entry.question}\n参考内容：{entry.excerpt}\n来源：{entry.source}", locator=entry.source, quote=entry.excerpt, private_body=entry.body
        )

    def resolve_public_reference(self, ref: EvidenceRef) -> KnowledgeEvidence:
        """Recover the exact canonical entry or fail closed on any altered field."""
        evidence = self._evidence(self._index.resolve_public_entry(ref.anchor_id))
        if public_knowledge_ref(evidence) != ref:
            raise ValueError("Knowledge reference cannot be resolved")
        return evidence

    def retrieve(self, query: str | KnowledgeQuery, limit: int = 8) -> list[KnowledgeEvidence]:
        limit = min(limit, 20) if limit > 0 else 8
        if isinstance(query, KnowledgeQuery):
            parts = [query.objective.strip()[:1000], query.question.strip()[:1000], "\n".join(query.previous_gaps).strip()[:2000]]
            if not query.objective.strip():
                parts.extend((query.jd.strip()[:12000], query.resume.strip()[:12000]))
            if not any(parts):
                parts = [{"projects": "简历 项目 深挖 个人职责 量化指标 技术取舍", "knowledge": "Agent 工程 原理 架构 工具调用 RAG 评测"}.get(query.focus, "Agent 工程 项目 深挖 系统设计 技术取舍")]
            query = "\n".join(part for part in parts if part)
        entries = self._index.search(query[:28000], limit)
        return [self._evidence(entry) for entry in entries]
