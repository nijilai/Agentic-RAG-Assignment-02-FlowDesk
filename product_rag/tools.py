"""Semantic search over the indexed FlowDesk documents."""

from typing import Literal, Optional

from langchain_core.tools import tool

import config
from ingest import get_collection

DocType = Literal["prd", "pricing", "releases", "competitive", "insights"]
_collection = get_collection()


@tool
def search_product_docs(query: str, doc_type: Optional[DocType] = None) -> list[dict]:
    """Search FlowDesk documents using a short, specific search phrase.

    Rewrite the question into a focused query. Omit doc_type to search all
    documents, or select prd for requirements and targets, pricing for plans
    and discounts, releases for shipped features and roadmap dates, competitive
    for competitors and win rates, or insights for customer feedback and metrics.
    The March 2026 competitive report may contain outdated FlowDesk prices.
    """
    results = _collection.query(
        query_texts=[query],
        n_results=config.SEARCH_TOP_K,
        where={"doc_type": doc_type} if doc_type else None,
    )

    # Chroma groups matches by query. We submitted one query, at index zero.
    chunks = []
    for i, chunk_id in enumerate(results["ids"][0]):
        metadata = results["metadatas"][0][i]
        chunks.append({
            "id": chunk_id,
            "text": results["documents"][0][i],
            "source": metadata["source"],
            "doc_type": metadata["doc_type"],
            "doc_date": metadata["doc_date"],
            "page": metadata["page"],
            "score": 1 - results["distances"][0][i],  # Cosine similarity
        })
    return chunks
