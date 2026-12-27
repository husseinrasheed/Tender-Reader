"""What is in the Tenders folder. Only looks, never opens or changes a file."""

import hashlib
import json
import os
import stat
from pathlib import Path

Listing = dict[str, tuple[int, int]]  # path inside the tender: size and modified time

_UNFINISHED = (".tmp", ".crdownload", ".part", ".partial")
_SYSTEM = ("desktop.ini", "thumbs.db")


def ignored(entry: os.DirEntry) -> bool:
    """Temporary, hidden and Windows' own files, and links that lead out of the tender."""
    name = entry.name.lower()
    if name.startswith(("~$", ".")) or name.endswith(_UNFINISHED) or name in _SYSTEM:
        return True
    if entry.is_symlink() or entry.is_junction():
        return True
    attributes = getattr(entry.stat(), "st_file_attributes", 0)  # Windows only
    return bool(attributes & stat.FILE_ATTRIBUTE_HIDDEN)


def listing(folder: Path) -> Listing:
    """Every file of a tender. Raises OSError rather than give a list with holes in it,
    because a missing file is taken out of the index."""
    found: Listing = {}
    waiting = [folder]
    while waiting:
        with os.scandir(waiting.pop()) as entries:
            for entry in entries:
                if ignored(entry):
                    continue
                if entry.is_dir():
                    waiting.append(Path(entry.path))
                elif entry.is_file():
                    info = entry.stat()
                    found[Path(entry.path).relative_to(folder).as_posix()] = (info.st_size, info.st_mtime_ns)
    return dict(sorted(found.items()))


def signature(files: Listing) -> str:
    """Changes when any name, size or modified time changes."""
    return hashlib.sha256(json.dumps(sorted(files.items())).encode()).hexdigest()


def root_content(root: Path) -> tuple[dict[str, Listing | None], list[str]]:
    """The tenders (None when one cannot be listed just now) and the loose files."""
    tenders: dict[str, Listing | None] = {}
    loose = []
    with os.scandir(root) as entries:
        for entry in entries:
            if ignored(entry):
                continue
            if not entry.is_dir():
                loose.append(entry.name)
                continue
            try:
                tenders[entry.name] = listing(Path(entry.path))
            except OSError:
                tenders[entry.name] = None
    return dict(sorted(tenders.items())), sorted(loose)
