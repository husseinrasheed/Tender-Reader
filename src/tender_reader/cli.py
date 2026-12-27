"""Command line for Tender Reader."""

import argparse
import json
import logging
import os
import sys
import time
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path

log = logging.getLogger("tender_reader")


def download_models(args: argparse.Namespace) -> int:
    # Plain HTTPS from one address passes company firewalls more easily than
    # Hugging Face's own transfer protocol. Must be set before the import.
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    # Trust what Windows trusts. Many companies inspect traffic with a certificate of their own.
    import truststore

    truststore.inject_into_ssl()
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
    from .models import EMBEDDER, RERANKER, download
    from .ocr import RapidOcr, Tesseract

    download(EMBEDDER)
    download(RERANKER)
    Tesseract.download()
    if args.rapidocr:
        RapidOcr.download()
    print(f"Models are in {models_dir()}")
    return 0


def read(args: argparse.Namespace) -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"  # reading never uses the network

    from transformers.utils import logging as transformers_logging

    from .indexer import tender_files
    from .ocr import ENGINES
    from .reader import Reader, SetupError

    transformers_logging.disable_progress_bar()
    source = args.path
    if not source.exists():
        print(f"{source} does not exist.")
        return 2
    files = [source] if source.is_file() else [p for p in tender_files(source) if p.name != "README.md"]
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


def index(args: argparse.Namespace) -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"

    from transformers.utils import logging as transformers_logging

    from .indexer import Indexer
    from .models import Embedder, ModelsMissing
    from .reader import Reader, SetupError

    transformers_logging.disable_progress_bar()
    if not args.folder.is_dir():
        print(f"{args.folder} is not a folder.")
        return 2
    try:
        indexer = Indexer(Reader(), Embedder())
        changes = indexer.update(args.folder.resolve(), retry=args.retry, done=lambda r: report(r, False))
    except (SetupError, ModelsMissing) as error:
        print(error)
        return 1
    print(f"\n{len(changes.read)} read, {changes.unchanged} unchanged, {len(changes.moved)} renamed, {len(changes.removed)} removed")
    return 0


def search(args: argparse.Namespace) -> int:
    from .models import Embedder, ModelsMissing, Reranker
    from .search import search as find
    from .settings import Settings
    from .store import TenderStore, closest

    store = TenderStore.open(args.tender)
    if store is None:
        names = closest(args.tender, TenderStore.all())
        print(f"No tender is called {args.tender!r}." + (f" Closest: {', '.join(names)}" if names else ""))
        return 2
    use = Settings.load().reranker if args.rerank is None else args.rerank
    try:
        embedder = Embedder()
        reranker = Reranker() if use or args.compare else None
    except ModelsMissing as error:
        print(error)
        return 1
    for title, model in [("off", None), ("on", reranker)] if args.compare else [("on" if use else "off", reranker)]:
        started = time.perf_counter()
        hits = find(store, args.question, embedder, model, args.limit)
        print(f"\n=== reranker {title}, {time.perf_counter() - started:.2f} s ===")
        for number, hit in enumerate(hits, start=1):
            place = f"page {hit.page}" if hit.paged else "no page numbers"
            print(f"\n{number}. {' > '.join([hit.tender, hit.file, *hit.path, place])}")
            if hit.scanned:
                print("   Scanned page. Check numbers, dates, prices and product names on the page itself.")
            print("   " + hit.text.replace("\n", "\n   "))
        if not hits:
            print("Nothing found.")
    store.close()
    return 0


def service(_: argparse.Namespace) -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"

    from .client import running
    from .system import Lock, log_to_file

    lock = Lock("service")
    # One that is just stopping needs some seconds to let go of its files.
    if running() or not lock.take(wait=45):
        print("Tender Reader is already running.")
        return 0
    log_to_file("service.log")
    log.info("Starting, version %s", version("tender-reader"))
    try:
        return _serve()
    except Exception:
        log.exception("Tender Reader could not start")
        print("Look at service.log for the reason.")
        return 1
    finally:
        log.info("Stopped")
        lock.close()


def _serve() -> int:
    from .models import Embedder, ModelsMissing, Reranker
    from .paths import tenders_dir
    from .service import Control, serve, step_back
    from .settings import Settings
    from .tools import Tools
    from .watcher import Watcher

    step_back()
    settings = Settings.load()
    try:
        embedder = Embedder()
        reranker = Reranker() if settings.reranker else None
    except ModelsMissing as error:
        log.error("%s", error)
        print(error)
        return 1

    def indexer():
        from transformers.utils import logging as transformers_logging

        from .indexer import Indexer
        from .reader import Reader

        transformers_logging.disable_progress_bar()
        return Indexer(Reader(), embedder)

    folder = tenders_dir()
    if not settings.tenders_folder and folder.parent.is_dir():
        folder.mkdir(exist_ok=True)
    log.info("Watching %s", folder)

    def tell(text: str) -> None:
        log.info("%s", text)
        control.message(text)

    tools = Tools(embedder, reranker, lambda: watcher.pending)
    watcher = Watcher(indexer, embedder.name, tell, searcher=embedder, searching=tools.searching)
    control = Control(watcher)
    serve(tools, watcher, control)
    return 0


def start_at_login(args: argparse.Namespace) -> int:
    from .system import can_start_with_windows, start_with_windows, starts_with_windows

    if args.state and can_start_with_windows():
        start_with_windows(args.state == "on")
    if not can_start_with_windows():
        print("Only an installed Tender Reader on Windows can start by itself.")
    else:
        print(f"Tender Reader starts with Windows: {'yes' if starts_with_windows() else 'no'}")
    return 0


def stop(_: argparse.Namespace) -> int:
    from .client import stop as stop_service

    print("Tender Reader is stopping." if stop_service() else "Tender Reader is not running.")
    return 0


def check(_: argparse.Namespace) -> int:
    os.environ["HF_HUB_OFFLINE"] = "1"
    from .check import run

    return 0 if run() else 1


def card_model(args: argparse.Namespace) -> int:
    from .settings import Settings

    settings = Settings.load()
    if args.name:
        from .ollama import OllamaProblem, refuse_cloud

        try:
            refuse_cloud(args.name)
        except OllamaProblem as problem:
            print(problem)
            return 2
        settings.card_model = "" if args.name == "off" else args.name
        settings.save()
    print(f"Model for the summary card: {settings.card_model or 'off'}")
    return 0


def folder(args: argparse.Namespace) -> int:
    from .paths import tenders_dir
    from .settings import Settings

    settings = Settings.load()
    if args.desktop:
        settings.tenders_folder = ""
    elif args.path:
        if not args.path.is_dir():
            print(f"{args.path} is not a folder.")
            return 2
        settings.tenders_folder = str(args.path.resolve())
    if args.path or args.desktop:
        settings.save()
    print(f"Tenders folder: {tenders_dir()}")
    return 0


def tenders(_: argparse.Namespace) -> int:
    from .store import TenderStore

    print("\n".join(TenderStore.all()) or "No tenders yet.")
    return 0


def set_reranker(args: argparse.Namespace) -> int:
    from .settings import Settings

    settings = Settings.load()
    settings.reranker = args.state == "on"
    settings.save()
    print(f"Reranker is {args.state}.")
    return 0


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

    command = commands.add_parser("index", help="prepare one tender folder for search")
    command.add_argument("folder", type=Path)
    command.add_argument("--retry", action="store_true", help="also read files that failed before")
    command.set_defaults(run=index)

    command = commands.add_parser("search", help="search one tender")
    command.add_argument("tender")
    command.add_argument("question")
    command.add_argument("--limit", type=int, choices=range(1, 6), default=3)
    command.add_argument("--rerank", action=argparse.BooleanOptionalAction, help="overrides the setting")
    command.add_argument("--compare", action="store_true", help="show results with the reranker off and on")
    command.set_defaults(run=search)

    command = commands.add_parser("service", help="watch the Tenders folder and answer Claude, until stopped")
    command.set_defaults(run=service)

    command = commands.add_parser("stop", help="stop the running service")
    command.set_defaults(run=stop)

    command = commands.add_parser("check", help="test that reading, OCR and search work on this computer")
    command.set_defaults(run=check)

    command = commands.add_parser("start-at-login", help="start with Windows, or show whether it does")
    command.add_argument("state", choices=["on", "off"], nargs="?")
    command.set_defaults(run=start_at_login)

    command = commands.add_parser("card-model", help="show or choose the Ollama model for the summary card")
    command.add_argument("name", nargs="?", help="for example qwen3.5:4b, or off")
    command.set_defaults(run=card_model)

    command = commands.add_parser("folder", help="show or change the Tenders folder")
    command.add_argument("path", type=Path, nargs="?")
    command.add_argument("--desktop", action="store_true", help="go back to Tenders on the Desktop")
    command.set_defaults(run=folder)

    command = commands.add_parser("tenders", help="list the prepared tenders")
    command.set_defaults(run=tenders)

    command = commands.add_parser("reranker", help="switch the reranker on or off")
    command.add_argument("state", choices=["on", "off"])
    command.set_defaults(run=set_reranker)

    args = parser.parse_args()
    return args.run(args)


if __name__ == "__main__":
    raise SystemExit(main())
