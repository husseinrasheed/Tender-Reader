import shutil
from pathlib import Path

import numpy as np
import pytest

from tender_reader import store as store_module
from tender_reader.indexer import Indexer
from tender_reader.models import EMBEDDER, RERANKER, Embedder, Reranker, folder
from tender_reader.normalise import match_query, normalise
from tender_reader.reader import Reader
from tender_reader.records import Block, FileResult, PageRecord
from tender_reader.search import fuse, rerank, search
from tender_reader.store import TenderStore, closest

FIXTURES = Path(__file__).parent / "fixtures"
needs_models = pytest.mark.skipif(
    not all((folder(m[0]) / m[2]).is_file() for m in (EMBEDDER, RERANKER)), reason="run 'tender-reader download-models' first"
)


class FakeEmbedder:
    """Gives every text the same vector, so only the keyword search decides."""

    name = "fake"

    def passages(self, texts):
        return np.ones((len(texts), 4), dtype=np.float32) / 2

    def query(self, text):
        return np.ones(4, dtype=np.float32) / 2


class CountingReader(Reader):
    def __init__(self):
        super().__init__()
        self.seen = []

    def read(self, path, name=None, progress=None):
        self.seen.append(name)
        return super().read(path, name, progress)


@pytest.fixture(autouse=True)
def own_index(tmp_path, monkeypatch):
    monkeypatch.setattr(store_module, "index_dir", lambda: tmp_path / "index")


def words(text):
    return len(text.split())


def make(name, texts, method="text"):
    store = TenderStore.create(name, "fake")
    blocks = [Block("text", i, t) for i, t in enumerate(texts, start=1)]
    pages = [PageRecord("a.pdf", b.page, method, 0.9) for b in blocks]
    store.save(FileResult("a.pdf", "x", "ok", pages=pages, blocks=blocks), words, FakeEmbedder())
    return store


@pytest.fixture
def indexer(monkeypatch):
    monkeypatch.setattr("tender_reader.indexer.token_counter", lambda: words)
    return Indexer(CountingReader(), FakeEmbedder())


def test_arabic_forms_match():
    assert normalise("الضَّمَانُ") == normalise("ضمان") == normalise("والضمـان")
    assert normalise("إدارة") == normalise("اداره") and normalise("مبنى") == normalise("مبني")
    assert normalise("١٥٪ من ٤٥٬٥٠٠") == "15٪ من 45500" and normalise("45,500") == "45500"


@pytest.mark.parametrize("question", ['bond" OR body:x', "NEAR(a b)", "AND", "*", "", "؟", "15/03/2027", "how is it", "a-b (c)"])
def test_any_question_is_safe(question):
    store = make("t", ["The bond is due 15/03/2027"])
    store.by_words(question, 5)
    store.close()


def test_filler_words_are_dropped_unless_alone():
    assert match_query("What is the bond?") == '"bond"'
    assert match_query("ما هي نسبة الضمان؟") == '"نسبه" OR "ضمان"'
    assert match_query("how is it") != ""


def test_keyword_search_finds_other_arabic_spellings():
    store = make("t", ["شروط الدفع", "قيمة الضمان الابتدائي 45,500"])
    assert store.hits(store.by_words("ضمان ابتدائى", 5))[0].page == 2
    assert store.hits(store.by_words("٤٥٥٠٠", 5))[0].page == 2
    store.close()


def test_fusion_prefers_what_both_rankings_like():
    assert fuse([[1, 2, 3], [3, 2, 9]])[0] in (2, 3)
    assert len(fuse([list(range(50)), list(range(50, 100))])) == 20


def test_the_best_merged_hit_is_not_lost_to_weak_ones():
    class PrefersTheLastThree:
        def scores(self, question, texts):
            return np.array([5, *[0] * (len(texts) - 4), 6, 7, 8], dtype=np.float32)

    store = make("t", [f"text {i}" for i in range(20)])
    assert rerank(store.hits(list(range(1, 21))), "q", PrefersTheLastThree())[0].id == 1
    store.close()


def test_tenders_do_not_leak():
    one, two = make("One", ["bid bond of 2%", "only in one"]), make("Two", ["bid bond of 5%"])
    texts = [h.text for h in search(two, "bid bond only in one", FakeEmbedder(), None, 5)]
    assert texts == ["bid bond of 5%"]
    assert {h.tender for h in search(one, "bond", FakeEmbedder(), None, 5)} == {"One"}
    assert one.path != two.path
    one.close(), two.close()


def test_hits_carry_page_and_scan_flag():
    store = make("t", ["one", "two bond"], method="ocr")
    hit = search(store, "bond", FakeEmbedder(), None, 1)[0]
    assert (hit.file, hit.page, hit.scanned) == ("a.pdf", 2, True)
    store.close()


def test_closest_names():
    names = ["NEPCO Substation", "Riyadh Metro", "مستشفى الرياض"]
    assert closest("nepco", names)[0] == "NEPCO Substation"
    assert closest("Riyad Metro", names)[0] == "Riyadh Metro"
    assert closest("مستشفي الرياض", names)[0] == "مستشفى الرياض"


def test_only_changes_are_processed(indexer, tmp_path):
    tender = tmp_path / "Tenders" / "NEPCO"
    (tender / "sub").mkdir(parents=True)
    shutil.copy(FIXTURES / "conditions.docx", tender)
    shutil.copy(FIXTURES / "prices.xlsx", tender / "sub")
    shutil.copy(FIXTURES / "locked.pdf", tender)
    (tender / "~$conditions.docx").write_bytes(b"x")
    (tender / "half.pdf.crdownload").write_bytes(b"x")

    first = indexer.update(tender)
    assert sorted(indexer.reader.seen) == ["conditions.docx", "locked.pdf", "sub/prices.xlsx"]
    assert [r.reason for r in first.read if r.status == "failed"] == ["The file is password-protected."]

    indexer.reader.seen.clear()
    assert indexer.update(tender).unchanged == 3 and not indexer.reader.seen
    indexer.update(tender, retry=True)
    assert indexer.reader.seen == ["locked.pdf"]

    indexer.reader.seen.clear()
    shutil.copy(FIXTURES / "addendum.eml", tender)  # added later
    (tender / "conditions.docx").rename(tender / "terms.docx")
    (tender / "locked.pdf").unlink()
    changes = indexer.update(tender)
    assert indexer.reader.seen == ["addendum.eml"]
    assert (changes.moved, changes.removed) == (["terms.docx"], ["locked.pdf"])

    store = TenderStore.open("NEPCO")
    assert {h.file for h in search(store, "deadline submission", FakeEmbedder(), None, 5)} >= {"terms.docx", "addendum.eml"}
    assert store.hits(store.by_words("terms.docx", 5))[0].file == "terms.docx"
    price = store.hits(store.by_words("P-117", 1))[0]
    assert price.path == ["Prices"] and price.text.startswith("Item | Description")

    (tender / "addendum.eml").unlink()
    indexer.update(tender)
    assert not [h for h in store.hits(store.by_words("addendum", 5)) if h.file == "addendum.eml"]
    chunks, rows = (store.db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in ("chunks", "words"))
    assert chunks == rows
    store.rename("NEPCO 2")
    assert TenderStore.open("NEPCO") is None
    assert search(store, "deadline", FakeEmbedder(), None, 1)[0].tender == "NEPCO 2"
    store.close()


def test_other_model_means_a_fresh_index(indexer, tmp_path):
    tender = tmp_path / "T"
    tender.mkdir()
    shutil.copy(FIXTURES / "addendum.eml", tender)
    indexer.update(tender)
    indexer.embedder.name = "other"
    assert len(indexer.update(tender).read) == 1
    assert len(TenderStore.all()) == 1


@needs_models
def test_real_models_find_the_clause_across_languages():
    from search_set import clauses

    embedder, reranker = Embedder(), Reranker()
    store = TenderStore.create("t", embedder.name)
    blocks = [b for i, (h, t) in enumerate(clauses("ar"), 1) for b in (Block("heading", i, h), Block("text", i, t))]
    store.save(FileResult("a.pdf", "x", "ok", blocks=blocks), words, embedder)
    for question in ("What is the penalty if we finish late?", "كم يوماً لدينا لإنهاء المشروع؟"):
        hits = search(store, question, embedder, reranker, 3)
        assert len(hits) == 3 and hits[0].score >= hits[1].score >= hits[2].score
        assert any(h.path[-1].startswith(("5.1", "5.2")) for h in hits)
    store.close()
