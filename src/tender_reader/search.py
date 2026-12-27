"""Find the best passages in one tender."""

from .models import Embedder, Reranker
from .store import Hit, TenderStore

CANDIDATES = 50  # taken from each ranking before they are merged
MERGED = 20  # kept after merging, and scored by the reranker
RRF_K = 60  # the usual constant for reciprocal rank fusion

# The reranker decides, but the merged order still counts for half as much. Alone, the
# reranker sometimes drops an exact match. Measured in scripts/compare_rerankers.py.
BLEND_K = 10
BLEND_MERGED = 0.5


def fuse(rankings: list[list[int]], keep: int = MERGED) -> list[int]:
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, id_ in enumerate(ranking, start=1):
            scores[id_] = scores.get(id_, 0) + 1 / (RRF_K + rank)
    return sorted(scores, key=lambda i: -scores[i])[:keep]


def rerank(hits: list[Hit], question: str, reranker: Reranker) -> list[Hit]:
    """`hits` come in merged order, best first."""
    scores = reranker.scores(question, [h.for_models() for h in hits])
    by_model = sorted(range(len(hits)), key=lambda i: -scores[i])
    for rank, i in enumerate(by_model, start=1):
        hits[i].score = 1 / (BLEND_K + rank) + BLEND_MERGED / (BLEND_K + i + 1)
    return sorted(hits, key=lambda h: -h.score)


def search(store: TenderStore, question: str, embedder: Embedder, reranker: Reranker | None, limit: int = 3) -> list[Hit]:
    """`reranker` is None when it is switched off in the settings."""
    merged = fuse([store.by_words(question, CANDIDATES), store.by_meaning(embedder.query(question), CANDIDATES)])
    hits = store.hits(merged)
    if reranker and hits:
        hits = rerank(hits, question, reranker)
    return hits[:limit]
