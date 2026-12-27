"""Turn one file into pages and blocks. Files are opened for reading only."""

import hashlib
import io
import logging
import math
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
from docling.backend.pdf_backend import PdfPageBackend
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.backend_options import EmailBackendOptions
from docling.datamodel.base_models import ConversionStatus, DocumentStream, InputFormat
from docling.datamodel.document import ConversionResult, InputDocument
from docling.datamodel.pipeline_options import (
    HeadingHierarchyOptions,
    PdfPipelineOptions,
    TableFormerMode,
    TableStructureOptions,
)
from docling.document_converter import (
    DocumentConverter,
    EmailFormatOption,
    PdfFormatOption,
)
from docling.utils.locks import pypdfium2_lock
from docling_core.types.doc import DocItemLabel, ListItem, SectionHeaderItem, TableItem, TextItem
from PIL import Image, ImageOps, ImageSequence

from .ocr import OcrEngine, Tesseract
from .paths import models_dir
from .pdf_backend import ArabicDocumentBackend, is_arabic
from .quality import clean_text, text_layer_problem
from .records import Block, FileResult, PageRecord

log = logging.getLogger(__name__)

FORMATS = {
    ".pdf": InputFormat.PDF,
    ".docx": InputFormat.DOCX,
    ".xlsx": InputFormat.XLSX,
    ".pptx": InputFormat.PPTX,
    ".msg": InputFormat.EMAIL,
    ".eml": InputFormat.EMAIL,
    **dict.fromkeys([".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"], InputFormat.IMAGE),
}
OLD_OFFICE = {".doc": "Word (.docx)", ".xls": "Excel (.xlsx)", ".ppt": "PowerPoint (.pptx)"}
OLE_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")

TEXT_BATCH = 8  # pages converted together; a failed batch is retried page by page
OCR_BATCH = 2
COVERED = 0.6  # share of a page under images that makes it a scan with a few typed words
FEW_WORDS = 200  # characters
A4_INCHES = 11.69  # long side of an A4 page

GET_MODELS = "Run install.ps1 again, or: tender-reader download-models"

Progress = Callable[[str, int, int], None]  # file, pages done, pages in the file


class ReadError(Exception):
    """A file that cannot be read, with a reason the user can act on."""


class SetupError(Exception):
    """Tender Reader itself is not ready. Raised to the caller, because no file is at fault."""


@dataclass
class PagePlan:
    page: int
    method: str  # text, ocr or empty
    note: str = ""


def sha256(path: Path) -> str:
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


class Reader:
    def __init__(self, ocr: OcrEngine | None = None, threads: int = 4, models: Path | None = None):
        self.ocr = ocr or Tesseract()
        self.threads = threads
        self.models = models or models_dir()
        self._converters: dict[str, DocumentConverter] = {}
        self._plans: dict[Path, tuple[tuple[int, int], list[PagePlan]]] = {}
        # Called with text, ocr or office, the number of pages or files, and the seconds they took.
        self.measured: Callable[[str, int, float], None] = lambda kind, units, seconds: None

    # ---- public -----------------------------------------------------------

    def read(self, path: Path, name: str | None = None, progress: Progress | None = None) -> FileResult:
        """Read one file. A bad file never raises, its result says why. SetupError does."""
        name = name or path.name
        digest = ""
        try:
            digest = sha256(path)
            kind = self._check(path)
            if kind is InputFormat.PDF:
                result = self._read_pdf(path, name, progress)
            elif kind is InputFormat.IMAGE:
                result = self._read_image(path, name, progress)
            else:
                result = self._read_office(path, name, kind)
        except SetupError:
            raise
        except ReadError as error:
            result = FileResult(name, digest, "failed", str(error))
        except PermissionError:
            result = FileResult(name, digest, "failed", "The file is open in another program or you have no access to it.")
        except Exception as error:
            log.exception("Could not read %s", name)
            result = FileResult(name, digest, "failed", f"The file could not be read ({type(error).__name__}). It may be damaged.")
        result.sha256 = digest
        if progress:
            total = max(len(result.pages), 1)
            progress(name, total, total)
        return result

    def plan(self, path: Path) -> dict[str, int]:
        """How many pages need what, without reading them. Empty for a file that will fail."""
        try:
            kind = self._check(path)
            if kind is InputFormat.PDF:
                plans = self._plan_pages(path, self._open_pdf(path))
                self._plans[path] = (_stamp(path), plans)
                return {method: sum(p.method == method for p in plans) for method in ("text", "ocr")}
            if kind is InputFormat.IMAGE:
                with Image.open(path) as image:
                    return {"ocr": getattr(image, "n_frames", 1)}
            return {"office": 1}
        except Exception:
            return {}  # reading it gives the reason

    # ---- checks before Docling --------------------------------------------

    @staticmethod
    def _check(path: Path) -> InputFormat:
        suffix = path.suffix.lower()
        if suffix in OLD_OFFICE:
            raise ReadError(f"Old Office format. Open it and save it as {OLD_OFFICE[suffix]}.")
        if suffix not in FORMATS:
            raise ReadError(f"File type {suffix or 'without extension'} is not supported.")
        with path.open("rb") as f:
            head = f.read(8)
        if not head:
            raise ReadError("The file is empty.")
        if head == OLE_MAGIC and suffix in (".docx", ".xlsx", ".pptx"):
            # An encrypted Office file is wrapped in the old binary container.
            raise ReadError("The file is password-protected.")
        return FORMATS[suffix]

    # ---- PDF --------------------------------------------------------------

    def _read_pdf(self, path: Path, name: str, progress: Progress | None) -> FileResult:
        started = time.perf_counter()
        total = self._open_pdf(path)
        stamp, plans = self._plans.pop(path, (None, []))
        if stamp != _stamp(path):
            plans = self._plan_pages(path, total)
        result = FileResult(name, "", "ok", seconds={"check": time.perf_counter() - started})
        done = 0
        for method, pages in _batches(plans):
            if method == "empty":
                result.pages += [PageRecord(name, p.page, "empty", note=p.note) for p in pages]
            else:
                self._converter(method)  # loading it is no measure of reading speed
                started = time.perf_counter()
                self._convert_pages(path, name, method, pages, result)
                spent = time.perf_counter() - started
                result.seconds[method] = result.seconds.get(method, 0) + spent
                self.measured(method, len(pages), spent)
            done += len(pages)
            if progress:
                progress(name, done, total)
        return _with_status(result)

    @staticmethod
    def _open_pdf(path: Path | bytes) -> int:
        """Page count, or a clear reason when the PDF does not open."""
        try:
            with pypdfium2_lock, pdfium.PdfDocument(path) as doc:
                pages = len(doc)
        except pdfium.PdfiumError as error:
            if "password" in str(error).lower():
                raise ReadError("The file is password-protected.") from error
            raise ReadError("The PDF is damaged and cannot be opened.") from error
        if not pages:
            raise ReadError("The PDF has no pages.")
        return pages

    def _plan_pages(self, path: Path, total: int) -> list[PagePlan]:
        """Choose text or OCR for each page, from the same text Docling would use."""
        plans: dict[int, PagePlan] = {}
        document = InputDocument(path_or_stream=path, format=InputFormat.PDF, backend=ArabicDocumentBackend)
        backend = document._backend
        try:
            for page in backend.iter_pages():
                try:
                    plans[page.page_no] = self._plan_page(page)
                finally:
                    page.unload()
        finally:
            backend.unload()
        # A page the parser could not even open may still render, so try OCR on it.
        return [plans.get(n) or PagePlan(n, "ocr", "text layer could not be read") for n in range(1, total + 1)]

    @staticmethod
    def _plan_page(page: PdfPageBackend) -> PagePlan:
        number = page.page_no
        if not page.is_valid():
            return PagePlan(number, "ocr", "text layer could not be read")
        every = list(page.get_text_cells())
        visible = page.get_visible_text_cells() or []
        size = page.get_size()
        area = max(size.width * size.height, 1)
        covered = min(sum(r.area() for r in page.get_bitmap_rects()) / area, 1)
        text = "\n".join(cell.text for cell in visible)
        letters = len("".join(text.split()))

        if not letters and every and covered >= COVERED:
            # Text hidden behind a scan is another program's OCR of unknown quality.
            return PagePlan(number, "ocr", "scan with a hidden text layer")
        if letters < FEW_WORDS and covered >= COVERED:
            return PagePlan(number, "ocr", "scanned page")
        problem = text_layer_problem(text)
        if not problem:
            return PagePlan(number, "text")
        if not letters and not _has_ink(page):
            return PagePlan(number, "empty", "blank page")
        if letters and problem == "no text layer" and covered < 0.05:
            return PagePlan(number, "text")  # a title page or divider with a few typed words
        return PagePlan(number, "ocr", problem)

    def _convert_pages(self, path: Path | bytes, name: str, method: str, plans: list[PagePlan], result: FileResult) -> None:
        first, last = plans[0].page, plans[-1].page
        converter = self._converter(method)  # a set-up problem must not look like a bad page
        source = DocumentStream(name="image.pdf", stream=io.BytesIO(path)) if isinstance(path, bytes) else path
        try:
            converted = converter.convert(source, raises_on_error=False, page_range=(first, last))
            failed = converted.status is not ConversionStatus.SUCCESS
        except Exception:
            log.exception("%s pages %d-%d", name, first, last)
            failed = True
        if not failed:
            for plan in plans:
                result.pages.append(PageRecord(name, plan.page, method, _confidence(converted, plan.page, method), plan.note))
            result.blocks += _blocks(converted)
        elif len(plans) > 1:
            for plan in plans:
                self._convert_pages(path, name, method, [plan], result)
        elif method == "text":
            plan = PagePlan(first, "ocr", "text layer could not be read")
            self._convert_pages(path, name, "ocr", [plan], result)
        else:
            result.pages.append(PageRecord(name, first, "failed", note="page could not be read"))

    # ---- other formats ----------------------------------------------------

    def _read_image(self, path: Path, name: str, progress: Progress | None) -> FileResult:
        self._converter("ocr")
        pdf = _image_as_pdf(path)
        result = FileResult(name, "", "ok")
        total = self._open_pdf(pdf)
        for page in range(1, total + 1):
            started = time.perf_counter()
            self._convert_pages(pdf, name, "ocr", [PagePlan(page, "ocr", "image file")], result)
            spent = time.perf_counter() - started
            result.seconds["ocr"] = result.seconds.get("ocr", 0) + spent
            self.measured("ocr", 1, spent)
            if progress:
                progress(name, page, total)
        return _with_status(result)

    def _read_office(self, path: Path, name: str, kind: InputFormat) -> FileResult:
        converter = self._converter("office")
        started = time.perf_counter()
        converted = converter.convert(path)
        spent = time.perf_counter() - started
        self.measured("office", 1, spent)
        # Sheets and slides count as pages. Word files and emails have no pages.
        numbers = sorted(converted.document.pages) or [1]
        return FileResult(
            name, "", "ok",
            paged=kind in (InputFormat.XLSX, InputFormat.PPTX),
            pages=[PageRecord(name, n, "text") for n in numbers],
            blocks=_with_sheet_names(converted) if kind is InputFormat.XLSX else _blocks(converted),
            seconds={"office": spent},
        )

    # ---- Docling set-up ---------------------------------------------------

    def _converter(self, method: str) -> DocumentConverter:
        """One converter per method, kept because loading its models is slow."""
        if method not in self._converters:
            if method == "office":
                self._converters[method] = DocumentConverter(
                    allowed_formats=[InputFormat.DOCX, InputFormat.XLSX, InputFormat.PPTX, InputFormat.EMAIL],
                    format_options={InputFormat.EMAIL: EmailFormatOption(backend_options=EmailBackendOptions(list_attachments=True))},
                )
            else:
                options = self._pdf_options(with_ocr=method == "ocr")
                converter = DocumentConverter(
                    allowed_formats=[InputFormat.PDF],
                    format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options, backend=ArabicDocumentBackend)},
                )
                try:
                    converter.initialize_pipeline(InputFormat.PDF)
                except Exception as error:
                    log.exception("Could not start the PDF reader")
                    if "tesseract" in str(error).lower():
                        raise SetupError("Tesseract with Arabic and English data is not installed. Run install.ps1 again.") from error
                    raise SetupError(f"The reading models are missing or incomplete. {GET_MODELS}") from error
                self._converters[method] = converter
        return self._converters[method]

    def _pdf_options(self, with_ocr: bool) -> PdfPipelineOptions:
        if not self.models.is_dir():
            raise SetupError(f"The reading models are not installed. {GET_MODELS}")
        options = PdfPipelineOptions(
            artifacts_path=self.models,  # with a local folder Docling never downloads
            enable_remote_services=False,
            do_ocr=with_ocr,
            do_table_structure=True,
            table_structure_options=TableStructureOptions(mode=TableFormerMode.FAST),
            heading_hierarchy_options=HeadingHierarchyOptions(enabled=True),
            accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU, num_threads=self.threads),
        )
        if with_ocr:
            options.ocr_options = self.ocr.options()
        return options


def _stamp(path: Path) -> tuple[int, int]:
    info = path.stat()
    return info.st_size, info.st_mtime_ns


def _with_status(result: FileResult) -> FileResult:
    failed = [p.page for p in result.pages if p.method == "failed"]
    if failed and len(failed) == len(result.pages):
        result.status, result.reason = "failed", "No page of the file could be read."
    elif failed:
        result.status = "partial"
        result.reason = f"Could not read page {', '.join(map(str, failed))}."
    return result


def _image_as_pdf(path: Path) -> bytes:
    """Put an image on PDF pages of its real size, in memory.

    Docling takes an image's pixels for points and tells Tesseract a far too low
    resolution. Tesseract then mistakes table lines for text and loses cells.
    """
    pages, sizes = [], []
    with Image.open(path) as image:
        for frame in ImageSequence.Iterator(image):
            dpi = float(frame.info.get("dpi", (0, 0))[0])
            if not 100 <= dpi <= 1200:  # missing, or a camera's meaningless 72
                dpi = max(frame.size) / A4_INCHES
            sizes.append(dpi)
            pages.append(ImageOps.exif_transpose(frame).convert("RGB"))
    target = io.BytesIO()
    with pypdfium2_lock:  # PDFium allows one user at a time, and view_page may be another
        writer = pdfium.PdfDocument.new()
        for page, dpi in zip(pages, sizes, strict=True):
            single = io.BytesIO()
            page.save(single, "PDF", resolution=dpi, quality=95)
            with pdfium.PdfDocument(single.getvalue()) as source:
                writer.import_pages(source)
        writer.save(target)
        writer.close()
    return target.getvalue()


def _batches(plans: list[PagePlan]) -> Iterable[tuple[str, list[PagePlan]]]:
    """Group neighbouring pages that use the same method."""
    batch: list[PagePlan] = []
    for plan in plans:
        limit = OCR_BATCH if plan.method == "ocr" else TEXT_BATCH
        if batch and (plan.method != batch[0].method or len(batch) >= limit):
            yield batch[0].method, batch
            batch = []
        batch.append(plan)
    if batch:
        yield batch[0].method, batch


def _has_ink(page: PdfPageBackend) -> bool:
    """Whether anything is drawn on the page, such as text converted to outlines."""
    dark = page.get_page_image(scale=0.5).convert("L").point(lambda v: v < 200, mode="1")
    return dark.getbbox() is not None


def _confidence(converted: ConversionResult, page: int, method: str) -> float | None:
    scores = converted.confidence.pages.get(page)
    if scores is None:
        return None
    value = float(scores.ocr_score if method == "ocr" else scores.parse_score)
    return None if math.isnan(value) else round(value, 3)


def _with_sheet_names(converted: ConversionResult) -> list[Block]:
    """Excel content with each sheet's name as its heading."""
    names = dict(enumerate((sheet.title for sheet in converted.input._backend.workbook.worksheets), start=1))
    blocks, page = [], 0
    for block in _blocks(converted):
        if block.page != page:
            page = block.page
            blocks.append(Block("heading", page, names.get(page, f"Sheet {page}"), level=1))
        if block.kind == "heading":
            block.level += 1
        blocks.append(block)
    return blocks


def _mostly_arabic(rows: list[list[str]]) -> bool:
    letters = [cell for row in rows for cell in row if any(ch.isalpha() for ch in cell)]
    return sum(map(is_arabic, letters)) * 2 > len(letters)


def _blocks(converted: ConversionResult) -> list[Block]:
    # In PDFs, table columns come in the order they are drawn, left to right.
    drawn = converted.input.format is InputFormat.PDF
    document = converted.document
    blocks: list[Block] = []
    for item, _ in document.iterate_items():
        page = item.prov[0].page_no if getattr(item, "prov", None) else 1
        if isinstance(item, TableItem):
            rows = [[clean_text(cell.text).strip() for cell in row] for row in item.data.grid]
            if not rows:
                continue
            if drawn and _mostly_arabic(rows):
                rows = [row[::-1] for row in rows]  # the first column is the rightmost one
            header = 0
            for row in item.data.grid:
                if not any(cell.column_header for cell in row):
                    break
                header += 1
            text = "\n".join(" | ".join(row) for row in rows)
            blocks.append(Block("table", page, text, rows=rows, header_rows=header))
        elif isinstance(item, TextItem) and item.text.strip():
            text = clean_text(item.text).strip()
            if isinstance(item, SectionHeaderItem):
                blocks.append(Block("heading", page, text, level=item.level))
            elif item.label is DocItemLabel.TITLE:
                blocks.append(Block("heading", page, text, level=1))
            elif isinstance(item, ListItem):
                blocks.append(Block("list", page, f"{item.marker} {text}".strip() if item.marker else text))
            else:
                blocks.append(Block("text", page, text))
    return blocks
