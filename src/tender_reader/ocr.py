"""OCR engines behind one small interface, so they can be compared or swapped."""

import os
import shutil
import sys
from pathlib import Path
from typing import Protocol

from docling.datamodel.pipeline_options import (
    OcrMode,
    OcrOptions,
    RapidOcrOptions,
    TesseractCliOcrOptions,
)

from .paths import data_dir, models_dir, tessdata_dir


OCR_SCALE = 4.0  # a PDF page has 72 points per inch, so this is 288 dpi


class OcrEngine(Protocol):
    name: str

    def options(self) -> OcrOptions:
        """Docling options that make this engine read whole pages."""
        ...


def find_tesseract() -> str:
    """Path of tesseract, or the bare name when it is not in a known place."""
    candidates = [
        Path(os.environ[var]) / sub / "tesseract.exe"
        for var, sub in (
            ("LOCALAPPDATA", "TenderReader/tesseract"),
            ("LOCALAPPDATA", "Programs/Tesseract-OCR"),
            ("PROGRAMFILES", "Tesseract-OCR"),
        )
        if var in os.environ
    ]
    if sys.platform == "darwin":  # programs started from the Finder do not get the PATH of the terminal
        candidates = [data_dir() / "tesseract/bin/tesseract", Path("/opt/homebrew/bin/tesseract")]
    for path in candidates:
        if path.is_file():
            return str(path)
    return shutil.which("tesseract") or "tesseract"


class Tesseract:
    name = "tesseract"
    # Tesseract 5.4 and later take short Arabic lines with many dots for dirt and drop
    # them without a word: a table lost the names of its items. The second line stops that.
    config = "tessedit_create_tsv 1\ntextord_noise_rejrows 0\n"
    data = "https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/"

    @classmethod
    def download(cls) -> None:
        """Fetch the language data, so any plain Tesseract installation will do."""
        import requests

        folder = tessdata_dir()
        (folder / "configs").mkdir(parents=True, exist_ok=True)
        # Tesseract looks for these settings beside the language data.
        (folder / "configs" / "tsv").write_text(cls.config, encoding="ascii")
        for language in ("eng", "osd", "ara"):  # ara last: its presence switches the folder on
            reply = requests.get(f"{cls.data}{language}.traineddata", timeout=60)
            reply.raise_for_status()
            part = folder / f"{language}.part"
            part.write_bytes(reply.content)
            part.replace(folder / f"{language}.traineddata")

    def options(self) -> OcrOptions:
        # With several threads, Tesseract gets many times slower as soon as another
        # program uses the processor, and it is no faster when alone. Tesseract
        # inherits this variable. Torch reads it when it loads, so load Torch first.
        import torch  # noqa: F401

        os.environ["OMP_THREAD_LIMIT"] = "1"
        # Docling lists the installed languages without passing its `path` option,
        # so a private language folder only works through this variable.
        if (tessdata_dir() / "ara.traineddata").is_file():
            os.environ["TESSDATA_PREFIX"] = str(tessdata_dir())
        return TesseractCliOcrOptions(
            lang=["ara", "eng"],
            mode=OcrMode.FULL_PAGE,
            tesseract_cmd=find_tesseract(),
            # Mode 11 only looks for words. Docling does the layout, and Tesseract's own
            # page analysis loses table cells between grid lines.
            psm=11,
            scale=OCR_SCALE,
        )


class RapidOcr:
    """For comparison only. Needs the "compare" dependency group and its own models."""

    name = "rapidocr"
    # From the models' own author. Docling's default source is a server in China.
    repos = {"det": "PaddlePaddle/PP-OCRv5_mobile_det_onnx", "rec": "PaddlePaddle/arabic_PP-OCRv5_mobile_rec_onnx"}

    @classmethod
    def download(cls) -> None:
        import yaml
        from huggingface_hub import snapshot_download

        for part, repo in cls.repos.items():
            snapshot_download(repo, local_dir=cls.folder() / part)
        # RapidOCR wants the alphabet as a plain list, one character per line.
        config = yaml.safe_load((cls.folder() / "rec" / "inference.yml").read_text(encoding="utf-8"))
        letters = config["PostProcess"]["character_dict"]
        (cls.folder() / "keys.txt").write_text("\n".join(letters) + "\n", encoding="utf-8")

    @staticmethod
    def folder() -> Path:
        return models_dir() / "rapidocr-arabic"

    def options(self) -> OcrOptions:
        import rapidocr

        bundled = Path(rapidocr.__file__).parent / "models" / "ch_ppocr_mobile_v2.0_cls_mobile.onnx"
        return RapidOcrOptions(
            lang=["arabic"],
            mode=OcrMode.FULL_PAGE,
            det_model_path=str(self.folder() / "det" / "inference.onnx"),
            rec_model_path=str(self.folder() / "rec" / "inference.onnx"),
            rec_keys_path=str(self.folder() / "keys.txt"),
            cls_model_path=str(bundled),
        )


ENGINES: dict[str, type[OcrEngine]] = {"tesseract": Tesseract, "rapidocr": RapidOcr}
