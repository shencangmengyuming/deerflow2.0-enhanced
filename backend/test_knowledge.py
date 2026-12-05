"""Offline knowledge diagnostic using synthetic, non-private material."""

from app.offerpilot.infrastructure.knowledge import KnowledgeIndex
from app.offerpilot.infrastructure.knowledge.index import Entry


def test_knowledge_search():
    index = KnowledgeIndex()
    index._build_index([Entry("fixture", "fixture.md", "Transactions", "What is atomicity?", "All or nothing.", "All or nothing.")])
    assert index.search("atomicity", limit=1)[0].id == "fixture"
