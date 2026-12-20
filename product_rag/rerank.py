"""Select the most relevant unique passages for the original question."""

from functools import lru_cache

import config


@lru_cache(maxsize=1)
def get_model():
    # Load only when reranking is enabled, and reuse across questions.
    from sentence_transformers import CrossEncoder

    return CrossEncoder(config.RERANK_MODEL)


def dedupe(chunks: list[dict]) -> list[dict]:
    """Keep the first occurrence of each passage across searches."""
    unique = {}
    for chunk in chunks:
        unique.setdefault(chunk["id"], chunk)
    return list(unique.values())


def rerank(question: str, chunks: list[dict], top_k: int = config.RERANK_TOP_K) -> list[dict]:
    """Keep the embedding rank for comparison without changing the input."""
    ordered = sorted(dedupe(chunks), key=lambda c: c["score"], reverse=True)
    ranked = [dict(chunk, embedding_rank=i) for i, chunk in enumerate(ordered, 1)]
    if not config.USE_RERANKER or not ranked:
        return ranked[:top_k]

    # Compare every candidate with the user's question before cutting to top_k.
    pairs = [(question, chunk["text"]) for chunk in ranked]
    scores = get_model().predict(pairs)
    for chunk, score in zip(ranked, scores, strict=True):
        chunk["rerank_score"] = float(score)
    ranked.sort(key=lambda c: c["rerank_score"], reverse=True)
    return ranked[:top_k]
