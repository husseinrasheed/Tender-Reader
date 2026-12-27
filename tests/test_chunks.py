from tender_reader.chunks import OVERLAP, TARGET, heading_rank, make_chunks
from tender_reader.records import Block, FileResult


def count(text):
    return len(text.split())


def chunks(*blocks, file="a.pdf"):
    return make_chunks(FileResult(file, "x", "ok", blocks=list(blocks)), count)


def H(text, page=1, level=1):
    return Block("heading", page, text, level=level)


def T(text, page=1):
    return Block("text", page, text)


def sentences(n, word="w"):
    return " ".join(f"{word}{i} is one short sentence here." for i in range(n))


def test_headings_nest_by_their_numbers_not_by_docling_levels():
    # Docling gave the title level 2 and the numbered headings level 1.
    result = chunks(H("Invitation to Tender", level=2), T("intro"), H("1. General"), H("1.1 Dates"), T("a"),
                    H("Note"), T("b"), H("1.2 Bonds", level=3), T("c"), H("2. Works"), T("d"))
    assert [c.path for c in result] == [
        ["Invitation to Tender"],
        ["Invitation to Tender", "1. General", "1.1 Dates"],
        ["Invitation to Tender", "1. General", "1.1 Dates", "Note"],
        ["Invitation to Tender", "1. General", "1.2 Bonds"],
        ["Invitation to Tender", "2. Works"],
    ]


def test_arabic_headings_nest():
    assert heading_rank("الباب الأول") < heading_rank("المادة 5") < heading_rank("أولاً: المواعيد") < heading_rank("1. عام")
    assert heading_rank("1.2 الضمانات") == heading_rank("١.٢ الضمانات") > heading_rank("1. عام")
    assert heading_rank("الضمانات") == heading_rank("Bonds") == 20


def test_word_files_keep_their_own_levels():
    result = chunks(H("Terms", level=1), H("Payment", level=2), T("a"), H("Tax", level=2), T("b"), file="a.docx")
    assert [c.path for c in result] == [["Terms", "Payment"], ["Terms", "Tax"]]


def test_long_text_is_cut_with_overlap_and_nothing_is_lost():
    text = sentences(200)
    result = chunks(H("1. A"), T(text))
    assert len(result) > 2 and all(count(c.text) <= TARGET + OVERLAP for c in result)
    assert set(text.split()) == {w for c in result for w in c.text.split()}
    for before, after in zip(result, result[1:], strict=False):
        assert after.text.split("\n")[0] in before.text


def test_text_without_sentence_ends_is_still_cut():
    text = " ".join(f"w{i}" for i in range(1500))
    result = chunks(T(text))
    assert max(count(c.text) for c in result) <= TARGET + OVERLAP
    assert " ".join(w for c in result for w in c.text.split()) == text


def test_a_chunk_never_spans_two_pages():
    result = chunks(H("1. A"), T("first", 1), T("second", 2))
    assert [(c.page, c.text) for c in result] == [(1, "first"), (2, "second")]


def test_heading_without_text_is_kept():
    result = chunks(H("1. Drawings"), H("2. Works"), T("a"), H("3. End"))
    assert [c.text for c in result] == ["1. Drawings", "a", "3. End"]


def table(rows, header_rows):
    return Block("table", 1, "", rows=rows, header_rows=header_rows)


def test_small_table_stays_whole_and_big_one_repeats_its_header():
    rows = [["Item", "Description", "Price"], *[[str(i), f"pump number {i} complete", str(i * 10)] for i in range(200)]]
    assert len(chunks(table(rows[:20], 1))) == 1
    for header_rows in (1, 0):  # 0: Docling did not recognise the header
        parts = chunks(table(rows, header_rows))
        assert len(parts) > 2 and all(c.text.startswith("Item | Description | Price\n") for c in parts)
        body = [line for c in parts for line in c.text.split("\n")[1:]]
        assert body == [" | ".join(r) for r in rows[1:]]


def test_one_huge_table_row_is_cut():
    parts = chunks(table([["A", "B"], ["1", " ".join(f"w{i}" for i in range(1000))]], 1))
    assert max(count(c.text) for c in parts) <= 460
    assert "w999" in parts[-1].text
