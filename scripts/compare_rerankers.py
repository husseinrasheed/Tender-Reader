"""Measure search on the invented tender, with the reranker off and on.

    uv run python scripts/compare_rerankers.py [name ...]
"""

import sys
import tempfile
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent / "tests"))
from search_set import clauses, questions

from tender_reader.models import RERANKER, Embedder, Reranker, token_counter
from tender_reader.records import Block, FileResult, PageRecord
from tender_reader.search import CANDIDATES, fuse, rerank
from tender_reader.store import _SCHEMA, TenderStore

RERANKERS = {
    "mmarco": RERANKER,
    "gte": ("onnx-community/gte-multilingual-reranker-base", "", "onnx/model_quantized.onnx"),
    "bge": ("onnx-community/bge-reranker-v2-m3-ONNX", "", "onnx/model_quantized.onnx"),
}


def store_for(language: str, folder: str, embedder: Embedder) -> TenderStore:
    store = TenderStore(Path(folder) / f"{language}.db")
    store.db.executescript(_SCHEMA)
    store.db.execute("INSERT INTO meta VALUES ('name', 'test')")
    blocks = [b for i, (h, t) in enumerate(clauses(language))
              for b in (Block("heading", i + 1, h, level=1), Block("text", i + 1, t))]
    pages = [PageRecord("conditions.pdf", i + 1, "text") for i in range(len(blocks) // 2)]
    store.save(FileResult("conditions.pdf", "x", "ok", pages=pages, blocks=blocks), token_counter(), embedder)
    return store


def main() -> None:
    names = sys.argv[1:] or ["mmarco"]
    embedder = Embedder()
    with tempfile.TemporaryDirectory() as folder:
        cases = []
        for text in ("en", "ar"):
            store = store_for(text, folder, embedder)
            for asked in ("en", "ar"):
                for question, right in questions(asked):
                    ids = fuse([store.by_words(question, CANDIDATES), store.by_meaning(embedder.query(question), CANDIDATES)])
                    cases.append((asked, text, question, right + 1, store.hits(ids)))
            store.close()
    report("off", cases, None)
    for name in names:
        report(name, cases, Reranker(spec=RERANKERS[name]))


def report(name: str, cases: list, reranker: Reranker | None) -> None:
    groups: dict[tuple[str, str], list[int]] = {}
    seconds = []
    for asked, text, question, right, hits in cases:
        if reranker:
            started = time.perf_counter()
            hits = rerank(hits, question, reranker)
            seconds.append(time.perf_counter() - started)
        pages = [h.page for h in hits]
        groups.setdefault((asked, text), []).append(pages.index(right) if right in pages else 99)
    for (asked, text), ranks in groups.items():
        first, three = (np.mean([r < k for r in ranks]) for k in (1, 3))
        print(f"{name:7} question {asked}, text {text}: first {first:.2f}  top 3 {three:.2f}  in 20 {np.mean([r < 20 for r in ranks]):.2f}", flush=True)
    if seconds:
        print(f"{name:7} {np.mean(seconds):.2f} s per question")


if __name__ == "__main__":
    main()
