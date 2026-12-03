"""Titan text embeddings and cosine-similarity ranking over registry records."""
import json
import math
import os

from registry.loader import searchable_text

EMBEDDING_MODEL = os.getenv("ROUTER_EMBEDDING_MODEL", "amazon.titan-embed-text-v2:0")
SEMANTIC_THRESHOLD = 0.35  # cosine gate used in the routing benchmark; untuned starting point


def normalize(vector: list[float]) -> list[float]:
    if not vector or any(not math.isfinite(x) for x in vector):
        raise ValueError("Embedding must be a nonempty finite vector")
    length = math.sqrt(sum(x * x for x in vector))
    if not length:
        raise ValueError("Embedding must have nonzero length")
    return [x / length for x in vector]


class TitanEmbedder:
    """Amazon Titan Text Embeddings via a bedrock-runtime client (or a fake with invoke_model)."""

    def __init__(self, client, model_id: str = EMBEDDING_MODEL):
        self.client = client
        self.model_id = model_id

    def embed(self, text: str) -> list[float]:
        response = self.client.invoke_model(
            modelId=self.model_id,
            contentType="application/json",
            accept="application/json",
            body=json.dumps({"inputText": text, "normalize": True}),
        )
        return normalize(json.loads(response["body"].read())["embedding"])


class SemanticIndex:
    """Catalog vectors for one set of records.

    Pass `vectors` (one per record, same order) to reuse precomputed embeddings, e.g. the Titan
    vectors stored in Aurora; otherwise they are computed from searchable_text().
    """

    def __init__(self, records: list[dict], embedder: TitanEmbedder, vectors=None):
        self.records = records
        self.embedder = embedder
        self.vectors = ([normalize(v) for v in vectors] if vectors is not None
                        else [embedder.embed(searchable_text(r)) for r in records])
        if len(self.vectors) != len(records):
            raise ValueError("Need exactly one vector per record")

    def rank(self, query: str) -> list[dict]:
        q = self.embedder.embed(query)
        if any(len(v) != len(q) for v in self.vectors):
            raise ValueError("Catalog and query embedding dimensions differ")
        return sorted(
            ({"record": r, "score": sum(a * b for a, b in zip(v, q))}
             for r, v in zip(self.records, self.vectors)),
            key=lambda c: c["score"], reverse=True,
        )
