"""How long do both stages take here? (Linux, with Chromium to make the test files)

uv run python scripts/time_tenders.py text 50 qwen3.5:4b    # or: scan 50, and off for no model

Makes an invented tender of that many different pages, a third of them Arabic, and prepares it
the way the service does, without the 30 seconds of waiting for files to settle."""

import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ["HF_HUB_OFFLINE"] = "1"

import make_fixtures as make  # noqa: E402

ENGLISH = """The Contractor shall install unit {n} at chainage {a} within {b} days after the written order of the Engineer.
Pipes of {a} mm diameter shall be tested at {c} bar for {b} hours before backfilling, and the results handed over the same week.
The price for item {n} includes supply, transport, storage, installation, testing and all taxes other than value added tax.
Concrete for foundation {n} shall reach a strength of {c} MPa after 28 days. Three samples are taken for every {b} cubic metres.
The Employer may order additional work of up to {c}% of the contract price. Work beyond that needs a written agreement.""".split("\n")
ARABIC = """يلتزم المقاول بتركيب الوحدة رقم {n} عند المحطة {a} خلال {b} يوماً من تاريخ أمر المهندس الخطي.
يتم اختبار الأنابيب بقطر {a} ملم تحت ضغط {c} بار لمدة {b} ساعة قبل الردم وتسلم النتائج في الأسبوع نفسه.
يشمل سعر البند رقم {n} التوريد والنقل والتخزين والتركيب والاختبار وجميع الرسوم عدا ضريبة القيمة المضافة.
يجب ألا تقل مقاومة الخرسانة للقاعدة رقم {n} عن {c} نيوتن بعد 28 يوماً، وتؤخذ ثلاث عينات لكل {b} متراً مكعباً.""".split("\n")


def document(pages: int, target: Path) -> None:
    out = ["<meta charset=utf-8><style>body{font:12pt 'Noto Naskh Arabic','DejaVu Sans'}section{break-after:page}"
           "table{border-collapse:collapse;width:100%}td{border:1px solid #000;padding:5px}</style>"]
    for page in range(1, pages + 1):
        blocks = make.AR if page % 3 == 0 else make.EN
        rtl = blocks is make.AR
        if page > 3:  # after the first pages, every page says something else
            blocks = [("h2", f"{'البند' if rtl else 'Clause'} {page}. {'الأعمال' if rtl else 'Works'}")]
            for line, text in enumerate((ARABIC if rtl else ENGLISH) * 2):
                blocks.append(("p", text.format(n=page * 10 + line, a=100 + page * 7 + line, b=3 + (page + line) % 40, c=5 + (page * line) % 60)))
        out.append(f'<section dir="{"rtl" if rtl else "ltr"}">' + make.html(blocks, rtl).split("</style>", 1)[1] + "</section>")
    source = target.with_suffix(".html")
    source.write_text("".join(out), encoding="utf-8")
    subprocess.run([make.CHROME, "--headless", "--no-sandbox", "--no-pdf-header-footer", f"--print-to-pdf={target}", source.as_uri()],
                   check=True, capture_output=True)
    source.unlink()


def main(kind: str, pages: int, model: str) -> None:
    from tender_reader.indexer import Indexer
    from tender_reader.models import Embedder
    from tender_reader.paths import data_dir
    from tender_reader.reader import Reader
    from tender_reader.settings import Settings
    from tender_reader.watcher import Watcher

    root = data_dir() / "Tenders"
    (root / "Timing").mkdir(parents=True)
    target = root / "Timing" / "tender.pdf"
    document(pages, data_dir() / "text.pdf")
    if kind == "scan":
        make.image_pdf([make.scan(data_dir() / "text.pdf", n) for n in range(pages)], target)
    else:
        (data_dir() / "text.pdf").rename(target)
    Settings(card_model="" if model == "off" else model).save()
    said = []
    embedder = Embedder()
    watcher = Watcher(lambda: Indexer(Reader(), embedder), embedder.name, said.append, lambda: root, searcher=embedder)
    watcher.look()
    watcher.retry("Timing")
    began = time.monotonic()
    watcher.tick()
    ready = time.monotonic() - began
    print(f"{kind}, {pages} pages, {target.stat().st_size / 1e6:.0f} MB: ready to search after {ready / 60:.1f} minutes", flush=True)
    while model != "off" and watcher.status()["tenders"][0]["card"] not in ("done", "basic"):
        watcher.tick()
    print(f"  fully done after {(time.monotonic() - began) / 60:.1f} minutes. "
          f"Most memory used, without Ollama: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6:.1f} GB")
    print("  " + "\n  ".join(said), (data_dir() / "speeds.json").read_text())
    watcher.stop()


if __name__ == "__main__":
    from tender_reader.paths import models_dir, tessdata_dir

    models, tessdata = models_dir(), tessdata_dir()
    with tempfile.TemporaryDirectory() as folder:
        for real in (models, tessdata):
            if real.exists():
                (Path(folder) / real.name).symlink_to(real)
        os.environ["TENDER_READER_DATA"] = folder
        main(sys.argv[1], int(sys.argv[2]), sys.argv[3])
