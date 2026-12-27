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


def desktop() -> Path:
    """The real Desktop. OneDrive moves it, so Windows is asked instead of guessing."""
    if os.name != "nt":
        return Path.home() / "Desktop"
    import ctypes
    import uuid

    folder_id = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID("B4BFCC3A-DB2C-424C-B029-7FE99A87C641").bytes_le)
    found = ctypes.c_wchar_p()
    result = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(folder_id), 0, None, ctypes.byref(found))
    try:
        if result != 0 or not found.value:
            raise OSError(f"Windows did not say where the Desktop is (error {result & 0xFFFFFFFF:#x})")
        return Path(found.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(found)


def tenders_dir() -> Path:
    from .settings import Settings

    chosen = Settings.load().tenders_folder
    return Path(chosen) if chosen else desktop() / "Tenders"
