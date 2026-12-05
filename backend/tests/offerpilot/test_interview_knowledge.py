"""Deterministic evidence retrieval from the existing BM25 index."""

import importlib
from dataclasses import FrozenInstanceError

import pytest

from app.offerpilot.infrastructure.knowledge import KnowledgeIndex


def retriever(index):
    return importlib.import_module("app.offerpilot.infrastructure.knowledge").InterviewKnowledgeRetriever(index)


@pytest.fixture
def knowledge_index(tmp_path):
    (tmp_path / "rag.md").write_text("# 检索系统\n## Q: RAG 混合检索与 rerank\nBM25 召回与向量召回融合，rerank 重排。\n## Q: RAG 如何评测\n使用召回率和答案忠实度。\n", encoding="utf-8")
    (tmp_path / "db.md").write_text("# 数据库\n## Q: 数据库事务隔离\n通过 MVCC 实现读一致性。\n", encoding="utf-8")
    return KnowledgeIndex.load(str(tmp_path), strict=True)


def test_retriever_returns_stable_evidence_ids(knowledge_index):
    adapter = retriever(knowledge_index)
    first = adapter.retrieve("RAG 混合检索与 rerank", limit=3)
    second = adapter.retrieve("RAG 混合检索与 rerank", limit=3)
    expected = knowledge_index.search("RAG 混合检索与 rerank", 3)
    assert [item.id for item in first] == [entry.id for entry in expected]
    assert [item.id for item in second] == [item.id for item in first]
    assert first
    assert all(item.source == "knowledge" and item.locator == "rag.md" for item in first)
    assert first[0].title == "RAG 混合检索与 rerank"
    assert "参考内容：BM25 召回与向量召回融合" in first[0].content
    ref = first[0].evidence_ref
    assert (ref.kind.value, ref.source_id, ref.anchor_id, ref.locator) == ("knowledge", first[0].id, first[0].id, "rag.md")
    assert ref.quote == expected[0].excerpt
    with pytest.raises(FrozenInstanceError):
        first[0].id = "model-invented-id"


def test_retrieval_is_isolated_and_empty_query_does_not_fabricate(knowledge_index):
    adapter = retriever(knowledge_index)
    assert adapter.retrieve("   ") == []
    assert adapter.retrieve("zzzzzzunknown") == []
    result = adapter.retrieve("RAG", 1)
    result.clear()
    assert len(adapter.retrieve("RAG", 1)) == 1


def test_limits_are_bounded_and_tied_results_stable_across_load_order(tmp_path):
    for number in reversed(range(25)):
        (tmp_path / f"{number:02}.md").write_text("# Topic\n## Q: RAG\nRAG evidence.\n", encoding="utf-8")
    index = KnowledgeIndex.load(str(tmp_path), strict=True)
    adapter = retriever(index)
    assert len(adapter.retrieve("RAG")) == 8
    assert len(adapter.retrieve("RAG", 0)) == 8
    assert len(adapter.retrieve("RAG", 1000)) == 20
    first = [item.id for item in adapter.retrieve("RAG", 20)]
    assert first == sorted(first)
    reloaded = KnowledgeIndex.load(str(tmp_path), strict=True)
    reloaded.documents.reverse()
    assert [item.id for item in retriever(reloaded).retrieve("RAG", 20)] == first


def test_context_query_is_local_and_bounded(knowledge_index):
    module = importlib.import_module("app.offerpilot.infrastructure.knowledge")
    adapter = retriever(knowledge_index)
    query = module.KnowledgeQuery(objective="RAG", jd="数据库事务隔离" * 2000, resume="数据库事务隔离" * 2000)
    result = adapter.retrieve(query)
    assert result
    assert all(item.locator == "rag.md" for item in result)
    query = module.KnowledgeQuery(jd="数据库事务隔离")
    assert adapter.retrieve(query)[0].locator == "db.md"
    query = module.KnowledgeQuery(objective="x" * 1000 + " RAG", question="x" * 1000 + " RAG", previous_gaps=("x" * 2000 + " RAG",))
    assert adapter.retrieve(query) == []


def test_required_index_cannot_be_missing():
    with pytest.raises(ValueError, match="Knowledge index is required"):
        retriever(None)


def test_public_reference_recovers_exact_canonical_entry_without_search(knowledge_index, monkeypatch):
    from app.offerpilot.interview.evidence import public_knowledge_ref

    adapter = retriever(knowledge_index)
    evidence = adapter.retrieve("RAG 混合检索与 rerank", 1)[0]
    public = public_knowledge_ref(evidence)
    monkeypatch.setattr(knowledge_index, "search", lambda *args: pytest.fail("reference recovery must not rerun BM25"))
    recovered = adapter.resolve_public_reference(public)
    assert recovered.id == evidence.id and recovered.locator == evidence.locator
    assert recovered.content == evidence.content
    assert public_knowledge_ref(recovered) == public
    assert ".md" not in public.locator and "参考内容" not in public.quote
    entry = knowledge_index.resolve_public_entry(public.anchor_id)
    assert entry.body
    original_body = entry.body
    entry.body = "changed by caller"
    assert knowledge_index.resolve_public_entry(public.anchor_id).body == original_body


@pytest.mark.parametrize("field", ["source_id", "anchor_id", "kind", "locator", "quote"])
def test_public_reference_recovery_fails_closed_for_unknown_or_altered_fields(knowledge_index, field):
    from dataclasses import replace

    from app.offerpilot.domain.shared.types import SourceKind
    from app.offerpilot.interview.evidence import public_knowledge_ref

    adapter = retriever(knowledge_index)
    public = public_knowledge_ref(adapter.retrieve("RAG", 1)[0])
    forged = replace(public, **{field: SourceKind.JD if field == "kind" else "unknown-private-sentinel"})
    with pytest.raises(ValueError, match="Knowledge reference cannot be resolved"):
        adapter.resolve_public_reference(forged)
