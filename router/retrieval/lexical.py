"""Keyword (token overlap) and BM25 ranking over registry records. No external services."""
import math
import re
from collections import Counter

from registry.loader import searchable_text

STOP_WORDS = {
    "a", "an", "and", "are", "for", "in", "is", "of", "on", "the", "to", "what", "which", "with",
    # Generic request words that add little routing value
    "can", "could", "would", "should", "how", "why", "please", "help", "review", "identify",
    "explain", "show", "tell", "key",
}
BM25_K1 = 1.2
BM25_B = 0.75
# Calibrated against the routing fixtures: a lone generic overlap (for example
# "triage") must not select an otherwise unrelated agent.
BM25_MIN_SCORE = 2.0


def tokenize(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in STOP_WORDS}


def search_records(records: list[dict], query: str, include_zero: bool = False) -> list[dict]:
    """Score = number of distinct query tokens found in the record's searchable text."""
    query_terms = tokenize(query)
    results = []
    for record in records:
        score = len(query_terms & tokenize(searchable_text(record)))
        if score > 0 or include_zero:
            results.append({"record": record, "score": score})
    return sorted(results, key=lambda x: x["score"], reverse=True)


class BM25:
    """Small in-memory Okapi BM25 with positive IDF (from the routing benchmark); no new dependency."""

    def __init__(self, records: list[dict], k1: float = BM25_K1, b: float = BM25_B):
        self.records, self.k1, self.b = records, k1, b
        self.frequencies = [Counter(t for t in re.findall(r"[a-z0-9]+", searchable_text(r))
                                    if t not in STOP_WORDS) for r in records]
        self.lengths = [sum(f.values()) for f in self.frequencies]
        self.average_length = sum(self.lengths) / len(records) if records else 0
        df = Counter(term for f in self.frequencies for term in f)
        self.idf = {t: math.log1p((len(records) - n + 0.5) / (n + 0.5)) for t, n in df.items()}

    def rank(self, query: str) -> list[dict]:
        terms = sorted(tokenize(query))
        results = []
        for record, freq, length in zip(self.records, self.frequencies, self.lengths):
            score = 0.0
            if self.average_length:
                norm = self.k1 * (1 - self.b + self.b * length / self.average_length)
                score = sum(self.idf.get(t, 0) * freq[t] * (self.k1 + 1) / (freq[t] + norm)
                            for t in terms if freq[t])
            results.append({"record": record, "score": score})
        return sorted(results, key=lambda c: (-c["score"], c["record"]["identity"]["id"]))


def bm25_rank(records: list[dict], query: str) -> list[dict]:
    """Rank every record with the shared local BM25 configuration."""
    return BM25(records).rank(query)
