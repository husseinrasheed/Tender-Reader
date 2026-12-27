"""Build the synthetic test files in tests/fixtures (developer tool, Linux).

The results are committed, so nobody needs Chromium or LibreOffice to run the
tests. All names, numbers and organisations are invented.

    uv run python scripts/make_fixtures.py
"""

import io
import random
import re
import subprocess
import sys
import tempfile
from email.message import EmailMessage
from pathlib import Path

import arabic_reshaper
import pypdfium2 as pdfium
from bidi.algorithm import get_display
from docx import Document
from docx.enum.table import WD_TABLE_DIRECTION
from docx.oxml import OxmlElement
from openpyxl import Workbook
from PIL import Image, ImageChops
from pptx import Presentation
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject, StreamObject
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

OUT = Path(__file__).parent.parent / "tests" / "fixtures"
CHROME = "/opt/pw-browsers/chromium"

AR = [
    ("h1", "كراسة الشروط والمواصفات"),
    ("p", "مشروع توريد وتركيب أنظمة التكييف المركزي لمبنى الإدارة العامة بمدينة الرياض."),
    ("h2", "أولاً: مواعيد المنافسة"),
    ("p", "آخر موعد لتقديم العروض هو يوم الخميس الموافق 15/03/2027 الساعة 10:00 صباحاً."),
    ("p", "يتم فتح المظاريف في نفس اليوم الساعة 11:30 صباحاً بمقر الإدارة العامة للمشتريات."),
    ("h2", "ثانياً: الضمانات المطلوبة"),
    ("p", "يقدم المتنافس ضماناً ابتدائياً بنسبة 2% من قيمة العرض ساري المفعول لمدة 90 يوماً."),
    ("p", "يقدم من ترسو عليه المنافسة ضماناً نهائياً بنسبة 5% من قيمة العقد خلال 15 يوماً."),
    ("table", [["البند", "الوصف", "الكمية", "سعر الوحدة"],
               ["1", "وحدة تكييف مركزي", "12", "45,500"],
               ["2", "مضخة مياه مبردة", "6", "18,250"],
               ["3", "لوحة تحكم رئيسية", "3", "9,800"]]),
    ("h2", "ثالثاً: المستندات المطلوبة"),
    ("p", "صورة من السجل التجاري وشهادة الزكاة وشهادة التأمينات الاجتماعية سارية المفعول."),
]
EN = [
    ("h1", "Invitation to Tender: Chilled Water System"),
    ("p", "Supply and installation of a central chilled water system for the head office building."),
    ("h2", "1. Key Dates"),
    ("p", "The deadline for submission of bids is 15 March 2027 at 10:00 local time."),
    ("p", "Clarification questions must be received no later than 1 March 2027."),
    ("h2", "2. Bid Security"),
    ("p", "Each bidder shall provide a bid bond of 2% of the bid value, valid for 90 days."),
    ("table", [["Item", "Description", "Qty", "Unit price"],
               ["1", "Air cooled chiller 500 kW", "12", "45,500"],
               ["2", "Chilled water pump", "6", "18,250"],
               ["3", "Main control panel", "3", "9,800"]]),
    ("h2", "3. Required Documents"),
    ("p", "Commercial registration, tax certificate and three reference projects are required."),
]


def html(blocks, rtl):
    out = [f'<html dir="{"rtl" if rtl else "ltr"}" lang="{"ar" if rtl else "en"}"><style>'
           "body{font:13pt 'Noto Naskh Arabic','DejaVu Sans';margin:1.5cm}"
           "table{border-collapse:collapse;width:100%}td{border:1px solid #000;padding:6px}</style>"]
    for tag, value in blocks:
        if tag == "table":
            rows = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in value)
            out.append(f"<table>{rows}</table>")
        else:
            out.append(f"<{tag}>{value}</{tag}>")
    return "<meta charset=utf-8>" + "".join(out)


def truth(blocks):
    lines = []
    for tag, value in blocks:
        lines += [" ".join(r) for r in value] if tag == "table" else [value]
    return "\n".join(lines)


def chrome_pdf(blocks, rtl, path):
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "page.html"
        page.write_text(html(blocks, rtl), encoding="utf-8")
        subprocess.run([CHROME, "--headless", "--no-sandbox", "--no-pdf-header-footer",
                        f"--print-to-pdf={path}", page.as_uri()], check=True, capture_output=True)


def drawn_pdf(path, shape, image=None):
    """Arabic drawn line by line. With an image, the text is hidden behind it."""
    font = next(Path("/usr/share/fonts").rglob("DejaVuSans.ttf"))
    pdfmetrics.registerFont(TTFont("dv", str(font)))
    c = Canvas(str(path), pagesize=A4)
    if image:
        c.drawImage(as_jpeg(image), 0, 0, *A4)
    y = 780
    for tag, value in AR:
        for line in [" ".join(r) for r in value] if tag == "table" else [value]:
            c.setFont("dv", 14 if tag.startswith("h") else 10)
            c.drawRightString(550, y, shape(line), mode=3 if image else None)
            y -= 26
    c.save()


def garbled_pdf(source, path):
    """Same page, but every ToUnicode entry points to a wrong letter."""
    writer = PdfWriter(clone_from=PdfReader(source))
    for page in writer.pages:
        for font in page["/Resources"]["/Font"].values():
            font = font.get_object()
            if "/ToUnicode" not in font:
                continue
            cmap = font["/ToUnicode"].get_object().get_data().decode("latin-1")

            def shift(m):
                return re.sub(r"(<[0-9A-Fa-f]+>\s+)<([0-9A-Fa-f]{4})>",
                              lambda n: f"{n[1]}<{0xE000 + int(n[2], 16) % 0x800:04X}>", m[0])

            cmap = re.sub(r"beginbfchar.*?endbfchar", shift, cmap, flags=re.S)
            cmap = re.sub(r"(<[0-9A-Fa-f]+>\s+<[0-9A-Fa-f]+>\s+)<([0-9A-Fa-f]{4})>",
                          lambda n: f"{n[1]}<{0xE000 + int(n[2], 16) % 0x800:04X}>", cmap)
            stream = StreamObject()
            stream.set_data(cmap.encode("latin-1"))
            font[NameObject("/ToUnicode")] = writer._add_object(stream)
    writer.write(path)


def scan(source, page_no=0, dpi=200, angle=0.6):
    """Render a page, then tilt it and add noise like an office scanner."""
    with pdfium.PdfDocument(source) as doc:
        image = doc[page_no].render(scale=dpi / 72).to_pil().convert("L")
    image = image.rotate(angle, fillcolor=255, resample=Image.Resampling.BICUBIC)
    noise = Image.effect_noise(image.size, 24).point(lambda v: 255 - abs(v - 128) // 2)
    return ImageChops.multiply(image, noise)


def as_jpeg(image):
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=70)
    return ImageReader(buffer)


def image_pdf(images, path):
    c = Canvas(str(path), pagesize=A4)
    for image in images:
        c.drawImage(as_jpeg(image), 0, 0, *A4)
        c.showPage()
    c.save()


def merge(paths, target):
    writer = PdfWriter()
    for path in paths:
        writer.append(path)
    writer.write(target)


def office():
    doc = Document()
    for rtl, (tag, value) in [(False, b) for b in EN] + [(True, b) for b in AR]:
        if tag == "table":
            table = doc.add_table(0, len(value[0]), style="Table Grid")
            for row in value:
                for cell, text in zip(table.add_row().cells, row, strict=True):
                    cell.text = text
            if rtl:
                table.table_direction = WD_TABLE_DIRECTION.RTL
            paragraphs = [p for row in table.rows for cell in row.cells for p in cell.paragraphs]
        else:
            paragraphs = [doc.add_paragraph(value) if tag == "p" else doc.add_heading(value, int(tag[1]))]
        for paragraph in paragraphs if rtl else []:
            paragraph._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
    doc.save(OUT / "conditions.docx")

    book = Workbook()
    sheet = book.active
    sheet.title = "Prices"
    sheet.append(["Item", "Description", "الوصف", "Qty", "Unit price", "Total"])
    for i in range(1, 41):
        sheet.append([i, f"Pump model P-{100 + i}", "مضخة مياه", i * 2, 1000 + i, i * 2 * (1000 + i)])
    other = book.create_sheet("الملاحظات")
    other.append(["ملاحظة", "القيمة"])
    other.append(["ضريبة القيمة المضافة", "15%"])
    book.save(OUT / "prices.xlsx")

    deck = Presentation()
    for title, body in [("Project scope", "Central chilled water system"),
                        ("نطاق العمل", "توريد وتركيب أنظمة التكييف")]:
        slide = deck.slides.add_slide(deck.slide_layouts[1])
        slide.shapes.title.text = title
        slide.placeholders[1].text = body
    deck.save(OUT / "scope.pptx")

    mail = EmailMessage()
    mail["Subject"] = "Addendum 1 - ملحق رقم 1"
    mail["From"], mail["To"] = "tenders@example.com", "bidders@example.com"
    mail["Date"] = "Mon, 01 Feb 2027 09:00:00 +0300"
    mail.set_content("The submission deadline is extended to 22 March 2027.\n"
                     "تم تمديد آخر موعد لتقديم العروض إلى 22/03/2027.\n")
    mail.add_attachment(b"placeholder", maintype="application", subtype="pdf", filename="addendum-1.pdf")
    (OUT / "addendum.eml").write_bytes(mail.as_bytes())


def main():
    random.seed(1)
    OUT.mkdir(parents=True, exist_ok=True)
    chrome_pdf(EN, False, OUT / "english.pdf")
    chrome_pdf(AR, True, OUT / "arabic.pdf")
    # Visual order with presentation forms, as old tools write it. Docling repairs this.
    drawn_pdf(OUT / "arabic-visual-order.pdf", lambda t: get_display(arabic_reshaper.reshape(t)))
    # Letters laid out left to right: the text layer reads back to front.
    drawn_pdf(OUT / "arabic-backwards.pdf", lambda t: t)
    garbled_pdf(OUT / "arabic.pdf", OUT / "arabic-garbled.pdf")
    arabic_scan = scan(OUT / "arabic.pdf")
    image_pdf([arabic_scan], OUT / "arabic-scan.pdf")
    drawn_pdf(OUT / "arabic-scan-hidden-text.pdf", lambda t: t, arabic_scan)
    merge([OUT / "english.pdf", OUT / "arabic-scan.pdf", OUT / "arabic.pdf"], OUT / "mixed.pdf")
    scan(OUT / "english.pdf", angle=-0.4).save(OUT / "english-scan.png")
    locked = PdfWriter(clone_from=OUT / "english.pdf")
    locked.encrypt("secret", algorithm="AES-256")
    locked.write(OUT / "locked.pdf")
    (OUT / "corrupt.pdf").write_bytes(b"%PDF-1.7\n" + bytes(random.randbytes(2000)))
    (OUT / "arabic.txt").write_text(truth(AR), encoding="utf-8")
    (OUT / "english.txt").write_text(truth(EN), encoding="utf-8")
    office()
    # A Word-like producer: DOCX exported to PDF, both scripts in one file.
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(OUT),
                    str(OUT / "conditions.docx")], check=True, capture_output=True)
    (OUT / "conditions.pdf").replace(OUT / "word-export.pdf")


if __name__ == "__main__":
    sys.exit(main())
