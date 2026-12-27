"""Reader tests on the synthetic files. PDF conversion needs the models and Tesseract."""

import hashlib
import os
import shutil
from pathlib import Path

import pytest
from PIL import Image

from tender_reader.ocr import find_tesseract
from tender_reader.paths import models_dir
from tender_reader.reader import Reader, SetupError

FIXTURES = Path(__file__).parent / "fixtures"
needs_models = pytest.mark.skipif(
    not models_dir().is_dir() or not shutil.which(find_tesseract()),
    reason="run 'tender-reader download-models' and install Tesseract first",
)


@pytest.fixture(scope="session")
def reader():
    return Reader()


def words(text):
    return "".join(ch if ch.isalnum() else " " for ch in text).split()


def found(result, truth):
    """Share of the true words that the reader found."""
    have = set(words(" ".join(b.text for b in result.blocks)))
    want = words((FIXTURES / truth).read_text(encoding="utf-8"))
    return sum(w in have for w in want) / len(want)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("english.pdf", ["text"]),
        ("arabic.pdf", ["text"]),
        ("arabic-visual-order.pdf", ["text"]),
        ("word-export.pdf", ["text"]),
        ("arabic-backwards.pdf", ["ocr"]),
        ("arabic-garbled.pdf", ["ocr"]),
        ("arabic-scan.pdf", ["ocr"]),
        ("arabic-scan-hidden-text.pdf", ["ocr"]),
        ("mixed.pdf", ["text", "ocr", "text"]),
    ],
)
def test_method_is_chosen_per_page(reader, name, expected):
    path = FIXTURES / name
    assert [p.method for p in reader._plan_pages(path, reader._open_pdf(path))] == expected


@pytest.mark.parametrize(("name", "reason"), [("locked.pdf", "password-protected"), ("corrupt.pdf", "damaged")])
def test_bad_pdf_gets_a_plain_reason(reader, name, reason):
    result = reader.read(FIXTURES / name)
    assert result.status == "failed" and reason in result.reason


def test_other_bad_files(reader, tmp_path):
    (tmp_path / "empty.docx").write_bytes(b"")
    (tmp_path / "broken.docx").write_bytes(b"not a zip file")
    (tmp_path / "locked.xlsx").write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + bytes(100))
    (tmp_path / "old.doc").write_bytes(b"x")
    (tmp_path / "drawing.dwg").write_bytes(b"x")
    reasons = {p.name: reader.read(p) for p in tmp_path.iterdir()}
    assert all(r.status == "failed" for r in reasons.values())
    assert "empty" in reasons["empty.docx"].reason
    assert "password-protected" in reasons["locked.xlsx"].reason
    assert "save it as Word" in reasons["old.doc"].reason
    assert "not supported" in reasons["drawing.dwg"].reason


def test_missing_models_are_not_blamed_on_the_file(tmp_path):
    with pytest.raises(SetupError, match="download-models"):
        Reader(models=tmp_path / "none").read(FIXTURES / "english.pdf")
    with pytest.raises(SetupError, match="incomplete"):
        Reader(models=tmp_path).read(FIXTURES / "english.pdf")


def test_office_files(reader):
    prices = reader.read(FIXTURES / "prices.xlsx")
    tables = [b for b in prices.blocks if b.kind == "table"]
    assert [b.page for b in tables] == [1, 2]
    assert tables[0].rows[0][:3] == ["Item", "Description", "الوصف"]
    assert len(tables[0].rows) == 41 and tables[0].header_rows == 1

    conditions = reader.read(FIXTURES / "conditions.docx")
    assert not conditions.paged
    assert [b.level for b in conditions.blocks if b.kind == "heading"][:2] == [1, 2]
    assert found(conditions, "arabic.txt") == found(conditions, "english.txt") == 1

    assert [p.page for p in reader.read(FIXTURES / "scope.pptx").pages] == [1, 2]
    mail = " ".join(b.text for b in reader.read(FIXTURES / "addendum.eml").blocks)
    assert "22 March 2027" in mail and "addendum-1.pdf" in mail


def test_files_are_never_changed(reader, tmp_path):
    copy = tmp_path / "conditions.docx"
    shutil.copy(FIXTURES / copy.name, copy)
    os.utime(copy, (1_000_000_000, 1_000_000_000))
    before = hashlib.sha256(copy.read_bytes()).hexdigest()
    assert reader.read(copy).sha256 == before
    assert hashlib.sha256(copy.read_bytes()).hexdigest() == before
    assert copy.stat().st_mtime == 1_000_000_000
    assert [p.name for p in tmp_path.iterdir()] == [copy.name]


@needs_models
@pytest.mark.parametrize(
    ("name", "truth", "least"),
    [("english.pdf", "english.txt", 1.0), ("arabic.pdf", "arabic.txt", 1.0),
     ("arabic-visual-order.pdf", "arabic.txt", 0.9),
     ("arabic-scan.pdf", "arabic.txt", 0.85), ("arabic-garbled.pdf", "arabic.txt", 0.85),
     ("english-scan.png", "english.txt", 0.95)],
)
def test_pdf_words_are_found(reader, name, truth, least):
    result = reader.read(FIXTURES / name)
    assert result.status == "ok"
    assert found(result, truth) >= least


@needs_models
@pytest.mark.parametrize("name", ["arabic.pdf", "word-export.pdf"])
def test_arabic_reads_in_the_right_order(reader, name):
    blocks = reader.read(FIXTURES / name).blocks
    table = next(b for b in blocks if b.kind == "table" and "البند" in b.text)
    assert table.rows == [
        ["البند", "الوصف", "الكمية", "سعر الوحدة"],
        ["1", "وحدة تكييف مركزي", "12", "45,500"],
        ["2", "مضخة مياه مبردة", "6", "18,250"],
        ["3", "لوحة تحكم رئيسية", "3", "9,800"],
    ]
    text = " ".join(b.text for b in blocks)
    for tag in (FIXTURES / "arabic.txt").read_text(encoding="utf-8").splitlines():
        if not tag[-1].isdigit() and not tag.startswith("البند"):
            assert tag in text


@needs_models
def test_arabic_scan_keeps_table_rows(reader):
    table = next(b for b in reader.read(FIXTURES / "arabic-scan.pdf").blocks if b.kind == "table")
    assert [row[1:] for row in table.rows[1:]] == [
        ["وحدة تكييف مركزي", "12", "45,500"],
        ["مضخة مياه مبردة", "6", "18,250"],
        ["لوحة تحكم رئيسية", "3", "9,800"],
    ]


@needs_models
def test_image_scan_keeps_every_price(reader):
    result = reader.read(FIXTURES / "english-scan.png")
    table = next(b for b in result.blocks if b.kind == "table")
    assert result.pages[0].method == "ocr"
    assert [row[-1] for row in table.rows] == ["Unit price", "45,500", "18,250", "9,800"]


@needs_models
def test_tiff_with_two_pages(reader, tmp_path):
    with Image.open(FIXTURES / "english-scan.png") as page:
        page.save(tmp_path / "fax.tif", save_all=True, append_images=[page.rotate(180)], dpi=(200, 200))
    result = reader.read(tmp_path / "fax.tif")
    assert [p.page for p in result.pages] == [1, 2]
    for number in (1, 2):  # the second page is upside down
        assert "bid bond of 2%" in " ".join(b.text for b in result.blocks if b.page == number)


@needs_models
def test_mixed_pdf_records_every_page(reader):
    seen = []
    result = reader.read(FIXTURES / "mixed.pdf", "a/mixed.pdf", lambda *step: seen.append(step))
    assert [(p.page, p.method) for p in result.pages] == [(1, "text"), (2, "ocr"), (3, "text")]
    assert all(p.file == "a/mixed.pdf" and p.confidence is not None for p in result.pages)
    assert {b.page for b in result.blocks} == {1, 2, 3}
    assert seen[-1] == ("a/mixed.pdf", 3, 3)
