"""Draws src/tender_reader/icon.ico: a page with a magnifying glass."""

from pathlib import Path

from PIL import Image, ImageDraw

BIG = 1024
picture = Image.new("RGBA", (BIG, BIG))
draw = ImageDraw.Draw(picture)
draw.rounded_rectangle((40, 40, 984, 984), 200, fill="#2563eb")
draw.rounded_rectangle((250, 170, 730, 830), 50, fill="white")
for y in (300, 420, 540):
    draw.rounded_rectangle((330, y, 650, y + 50), 25, fill="#93b4f5")
draw.line((730, 760, 860, 890), fill="#1b1f27", width=90)
draw.ellipse((500, 530, 800, 830), fill="#e8effd", outline="#1b1f27", width=60)
picture.save(Path(__file__).parent.parent / "src/tender_reader/icon.ico", sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 256)])
