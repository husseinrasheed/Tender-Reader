"""Where Tender Reader keeps its own data. Never inside the user's tender folders."""

import os
from pathlib import Path


def data_dir() -> Path:
    override = os.environ.get("TENDER_READER_DATA")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "TenderReader"
    if os.name == "nt":  # some programs start others without this variable
        return Path.home() / "AppData" / "Local" / "TenderReader"
    return Path.home() / ".local" / "share" / "TenderReader"


def models_dir() -> Path:
    return data_dir() / "models"


def tessdata_dir() -> Path:
    return data_dir() / "tessdata"
