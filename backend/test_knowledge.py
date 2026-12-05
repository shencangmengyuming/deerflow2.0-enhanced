#!/usr/bin/env python
"""Test knowledge base functionality."""

import os
import sys

# Add parent directory to path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.offerpilot.infrastructure.knowledge import KnowledgeIndex


def main():
    print("=" * 60)
    print("Knowledge Base Test")
    print("=" * 60)
    print()

    # Load knowledge base
    knowledge_dir = os.path.join(os.path.dirname(__file__), "knowledge")
    print(f"Loading knowledge from: {knowledge_dir}")

    if not os.path.exists(knowledge_dir):
        print(f"❌ Knowledge directory not found: {knowledge_dir}")
        return 1

    index = KnowledgeIndex.load(knowledge_dir)
    print(f"✓ Loaded {len(index)} entries")
    print()

    # List first 5 entries
    print("=== First 5 Entries ===")
    entries = index.entries()
    for i, entry in enumerate(entries[:5], 1):
        print(f"{i}. {entry.title} - {entry.question}")
        print(f"   Source: {entry.source}")
        print(f"   Excerpt: {entry.excerpt[:100]}...")
        print()

    # Test search queries
    test_queries = [
        "微服务",
        "microservices",
        "分布式系统",
        "testing",
        "code review",
        "数据库设计",
    ]

    print("=== Search Tests ===")
    for query in test_queries:
        print(f"\nQuery: '{query}'")
        results = index.search(query, limit=3)

        if not results:
            print("  No results")
            continue

        for i, entry in enumerate(results, 1):
            print(f"  {i}. [{entry.score:.4f}] {entry.question}")
            print(f"     {entry.title} ({entry.source})")

    print()
    print("=" * 60)
    print("✓ Knowledge base test completed")
    print("=" * 60)
    return 0


if __name__ == "__main__":
    sys.exit(main())
