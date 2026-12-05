"""Knowledge base search router."""

from fastapi import APIRouter, Query, Request

router = APIRouter()


@router.get("/knowledge/search")
async def search_knowledge(
    request: Request,
    q: str = Query(..., description="Search query"),
    limit: int = Query(5, ge=1, le=50, description="Maximum results"),
):
    """
    Search knowledge base.

    Args:
        q: Search query
        limit: Maximum number of results (1-50)

    Returns:
        List of matching knowledge entries with scores
    """
    knowledge_index = request.app.state.knowledge_index

    if not knowledge_index or len(knowledge_index) == 0:
        return {"results": [], "total": 0}

    results = knowledge_index.search(q, limit)

    return {
        "results": [
            {
                "id": entry.id,
                "source": entry.source,
                "title": entry.title,
                "question": entry.question,
                "excerpt": entry.excerpt,
                "score": entry.score,
            }
            for entry in results
        ],
        "total": len(results),
    }


@router.get("/knowledge/entries")
async def list_knowledge_entries(request: Request):
    """
    List all knowledge entries.

    Returns:
        List of all entries (without body content)
    """
    knowledge_index = request.app.state.knowledge_index

    if not knowledge_index or len(knowledge_index) == 0:
        return {"entries": [], "total": 0}

    entries = knowledge_index.entries()

    return {
        "entries": [
            {
                "id": entry.id,
                "source": entry.source,
                "title": entry.title,
                "question": entry.question,
                "excerpt": entry.excerpt,
            }
            for entry in entries
        ],
        "total": len(entries),
    }
