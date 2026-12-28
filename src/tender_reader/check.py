"""Does everything work on this computer? Reads a built-in Arabic scan and searches it."""

import tempfile
import time
from collections.abc import Callable
from pathlib import Path

SCAN = Path(__file__).with_name("check.pdf")  # an invented tender page, scanned
# Printed on that page. Each Tesseract version misreads another word or two, so not all are asked for.
WORDS = ("الشروط والمواصفات توريد وتركيب أنظمة التكييف المركزي الإدارة العامة الرياض المنافسة العروض الخميس الموافق الساعة المظاريف "
         "الضمانات المطلوبة المتنافس بنسبة العرض المفعول العقد الكمية الوحدة مضخة مياه لوحة تحكم المستندات السجل التجاري الزكاة "
         "15/03/2027 45,500 18,250").split()
ENOUGH = 0.9  # losing whole lines must fail: that costs six words or more


def _programs() -> str:
    # These fail first when Microsoft's Visual C++ files are missing.
    import cv2
    import docling_parse  # noqa: F401
    import onnxruntime
    import torch

    return f"torch {torch.__version__}, onnxruntime {onnxruntime.__version__}, opencv {cv2.__version__}"


def _window() -> str:
    import sys
    import tkinter

    if sys.platform == "linux":  # often without a screen
        return f"Tcl {tkinter.Tcl().eval('info patchlevel')}"
    if sys.platform == "win32":
        import pystray  # noqa: F401

    root = tkinter.Tk()
    root.withdraw()
    version = root.tk.call("info", "patchlevel")
    root.destroy()
    return f"Tk {version}"


def _reading() -> str:
    from transformers.utils import logging as transformers_logging

    from .reader import Reader

    transformers_logging.disable_progress_bar()
    result = Reader().read(SCAN)
    if result.status != "ok":
        raise RuntimeError(result.reason)
    return f"{_enough(chr(10).join(b.text for b in result.blocks))}, in {result.seconds['ocr']:.0f} seconds"


def _enough(text: str) -> str:
    missing = [w for w in WORDS if w not in text]
    found = f"{len(WORDS) - len(missing)} of {len(WORDS)} words of an Arabic scan were read"
    if len(missing) > len(WORDS) * (1 - ENOUGH):
        raise RuntimeError(f"only {found}. Missing: {', '.join(missing)}")
    return found


def _search() -> str:
    from . import store as store_module
    from .indexer import Indexer
    from .models import Embedder, Reranker
    from .records import Block, FileResult
    from .search import search

    class NoReader:
        def plan(self, path):
            return {"text": 2}

        def read(self, path, name, progress=None):
            blocks = [Block("text", 1, "يقدم المتنافس ضماناً ابتدائياً بنسبة 2%"), Block("text", 2, "The pump room is in the basement")]
            return FileResult(name, "x", "ok", blocks=blocks)

    embedder, reranker = Embedder(), Reranker()
    real = store_module.index_dir
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        tender = Path(folder) / "check"
        tender.mkdir()
        (tender / "a.txt").write_text("x")
        store_module.index_dir = lambda: Path(folder) / "index"  # never the user's own index
        try:
            Indexer(NoReader(), embedder).update(tender)
            store = store_module.TenderStore.open("check")
            started = time.perf_counter()
            hits = search(store, "What is the bid bond?", embedder, reranker, 1)
            spent = time.perf_counter() - started
            store.close()
        finally:
            store_module.index_dir = real
    if hits[0].page != 1:
        raise RuntimeError("the search gave the wrong answer")
    return f"question answered in {spent:.1f} seconds"


CHECKS: tuple[tuple[str, Callable[[], str]], ...] = (("Programs", _programs), ("Window", _window), ("Reading and OCR", _reading), ("Search", _search))


def run(say: Callable[[str], None] = print) -> bool:
    good = True
    for name, check in CHECKS:
        try:
            say(f"OK      {name}: {check()}")
        except Exception as error:
            good = False
            say(f"FAILED  {name}: {error}")
            if name == "Programs":
                say("        If this names a missing DLL, install Microsoft's Visual C++ files (needs an administrator):\n"
                    "        https://aka.ms/vs/17/release/vc_redist.x64.exe")
                break  # nothing else can work
    return good
