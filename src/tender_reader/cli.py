"""Command line for Tender Reader."""

import argparse
import json
import logging
import os
import sys
from dataclasses import asdict
from pathlib import Path


def download_models(args: argparse.Namespace) -> int:
    # Plain HTTPS from one address passes company firewalls more easily than
    # Hugging Face's own transfer protocol. Must be set before the import.
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    from docling.utils.model_downloader import download_models as fetch

    from .paths import models_dir

    fetch(
        output_dir=models_dir(),
        progress=True,
        with_code_formula=False,
        with_picture_classifier=False,
        with_form_field_classifier=False,
        with_rapidocr=False,
    )
    from .ocr import RapidOcr, Tesseract

    Tesseract.download()
    if args.rapidocr:
        RapidOcr.download()
    print(f"Models are in {models_dir()}")
    return 0


def read(args: argparse.Namespace) -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"  # reading never uses the network

    from transformers.utils import logging as transformers_logging

    from .ocr import ENGINES
    from .reader import Reader, SetupError

    transformers_logging.disable_progress_bar()
    source = args.path
    if not source.exists():
        print(f"{source} does not exist.")
        return 2
    files = [source] if source.is_file() else sorted(p for p in source.rglob("*") if p.is_file() and not skip(p))
    root = source.parent if source.is_file() else source
    reader = Reader(ENGINES[args.ocr](), threads=args.threads)
    failures = 0
    for path in files:
        name = path.relative_to(root).as_posix()
        try:
            result = reader.read(path, name)
        except SetupError as error:
            print(f"\n{error}")
            return 1
        failures += result.status == "failed"
        report(result, args.show)
        if args.out:
            target = args.out / f"{name}.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(asdict(result), ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{len(files)} files, {failures} failed")
    return 0


def skip(path: Path) -> bool:
    return path.name.startswith(("~$", ".")) or path.suffix.lower() in (".tmp", ".crdownload") or path.name == "README.md"


def report(result, show: bool) -> None:
    spent = ", ".join(f"{k} {v:.1f}s" for k, v in result.seconds.items())
    print(f"\n{result.file}: {result.status.upper()} {result.reason} [{spent}]")
    for page in result.pages:
        score = "-" if page.confidence is None else f"{page.confidence:.2f}"
        label = "page" if result.paged else "part"
        print(f"  {label} {page.page}: {page.method:6} confidence {score}  {page.note}")
    if show:
        for block in result.blocks:
            mark = "#" * block.level + " " if block.kind == "heading" else ""
            print(f"    [{block.page} {block.kind}] {mark}{block.text}")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to a legacy code page
    logging.basicConfig(level=logging.WARNING)
    parser = argparse.ArgumentParser(prog="tender-reader")
    commands = parser.add_subparsers(required=True)

    command = commands.add_parser("download-models", help="download the reading models (needs internet)")
    command.add_argument("--rapidocr", action="store_true", help="also fetch the engine used for comparison")
    command.set_defaults(run=download_models)

    command = commands.add_parser("read", help="read a file or folder and show what was found")
    command.add_argument("path", type=Path)
    command.add_argument("--ocr", choices=["tesseract", "rapidocr"], default="tesseract")
    command.add_argument("--threads", type=int, default=4)
    command.add_argument("--show", action="store_true", help="print the text as well")
    command.add_argument("--out", type=Path, help="folder for the full result as JSON")
    command.set_defaults(run=read)

    args = parser.parse_args()
    return args.run(args)
