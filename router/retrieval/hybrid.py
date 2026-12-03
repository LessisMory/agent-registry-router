"""Reciprocal rank fusion (RRF) of semantic and lexical rankings."""

RRF_K = 60


def rrf_fuse(semantic: list[dict], lexical: list[dict], k: int = RRF_K) -> list[dict]:
    """Fuse by rank; only positive lexical hits contribute. Keeps the cosine as `semantic_score`."""
    lexical_ranks = {c["record"]["identity"]["id"]: i for i, c in enumerate(lexical, 1) if c["score"] > 0}
    fused = []
    for i, c in enumerate(semantic, 1):
        rid = c["record"]["identity"]["id"]
        score = 1 / (k + i) + (1 / (k + lexical_ranks[rid]) if rid in lexical_ranks else 0)
        fused.append({"record": c["record"], "score": score, "semantic_score": c["score"]})
    return sorted(fused, key=lambda c: c["score"], reverse=True)
