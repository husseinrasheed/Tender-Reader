from docling_core.types.doc import BoundingBox, CoordOrigin
from docling_core.types.doc.page import BoundingRectangle, TextCell

from tender_reader.pdf_backend import in_reading_order


def cells(*lines):
    """Lines of (x, text), as drawn: 10 points high, top line first."""
    result = []
    for row, line in enumerate(lines):
        for x, text in line:
            box = BoundingBox(l=x, r=x + 18, t=row * 14, b=row * 14 + 10, coord_origin=CoordOrigin.TOPLEFT)
            result.append(TextCell(rect=BoundingRectangle.from_bounding_box(box), text=text, orig=text, from_ocr=False))
    return result


def read(*lines):
    return [cell.text for cell in in_reading_order(cells(*lines))]


def test_arabic_lines_read_right_to_left_and_top_down():
    assert read([(0, "مركزي"), (20, "تكييف"), (40, "وحدة")], [(20, "بارد"), (40, "نوع")]) == [
        "وحدة", "تكييف", "مركزي", "نوع", "بارد",
    ]


def test_english_phrase_inside_arabic_stays_in_order():
    assert read([(0, "مركزي"), (20, "Air"), (40, "cooled"), (60, "500"), (80, "chiller"), (100, "مبرد")]) == [
        "مبرد", "Air", "cooled", "500", "chiller", "مركزي",
    ]


def test_english_column_beside_an_arabic_one():
    assert read([(0, "500"), (20, "kW"), (100, "مركزي"), (120, "تكييف")])[:2] == ["500", "kW"]
