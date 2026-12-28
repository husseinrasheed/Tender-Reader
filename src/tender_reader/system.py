"""Small things around the app: its logs, starting it only once, and starting it with Windows."""

import faulthandler
import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .paths import data_dir

LOG_BYTES, LOG_FILES = 1_000_000, 3
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_SWITCHED_OFF = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"  # by the user, in Windows Settings
_NAME = "TenderReader"
MAC = sys.platform == "darwin"  # still in testing


# ---- logs -----------------------------------------------------------------


def logs_dir() -> Path:
    return data_dir() / "logs"


def output_file() -> Path:
    """What the service prints, crashes of its libraries included. New for every start."""
    return logs_dir() / "last-start.txt"


def log_to_file(name: str) -> None:
    """Names of tenders and files get into the logs. Questions and document text do not."""
    logs_dir().mkdir(parents=True, exist_ok=True)
    to_file = RotatingFileHandler(logs_dir() / name, maxBytes=LOG_BYTES, backupCount=LOG_FILES - 1, encoding="utf-8")
    to_file.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    root = logging.getLogger()
    root.handlers = [to_file]
    if sys.stderr:  # None in a program without a console
        to_screen = logging.StreamHandler()
        to_screen.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M"))
        root.addHandler(to_screen)
        faulthandler.enable()
    root.setLevel(logging.WARNING)
    logging.getLogger("tender_reader").setLevel(logging.INFO)


# ---- only once ------------------------------------------------------------


class Lock:
    """Held by one program at a time. Windows and Linux let go of it when that program ends, however it ends."""

    def __init__(self, name: str):
        data_dir().mkdir(parents=True, exist_ok=True)
        self._file = open(data_dir() / f"{name}.lock", "a+b")  # noqa: SIM115 - open as long as the program runs

    def take(self, wait: float = 0) -> bool:
        end = time.monotonic() + wait
        while not self._try():
            if time.monotonic() >= end:
                return False
            time.sleep(0.3)
        return True

    def _try(self) -> bool:
        try:
            if os.name == "nt":
                import msvcrt

                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def close(self) -> None:
        self._file.close()


# ---- with Windows ---------------------------------------------------------


def can_start_with_windows() -> bool:
    return os.name == "nt" and _window_program().is_file()


def _window_program() -> Path:
    return Path(sys.executable).with_name("tender-reader-window.exe")


def starts_with_windows() -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as key:
            winreg.QueryValueEx(key, _NAME)
    except OSError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _SWITCHED_OFF) as key:
            return not winreg.QueryValueEx(key, _NAME)[0][0] & 1
    except (OSError, IndexError, TypeError):
        return True


def start_with_windows(on: bool) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN) as key:
        if on:
            winreg.SetValueEx(key, _NAME, 0, winreg.REG_SZ, f'"{_window_program()}" --hidden')
        else:
            _forget(winreg, key)
    if on:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _SWITCHED_OFF, 0, winreg.KEY_SET_VALUE) as key:
                _forget(winreg, key)
        except OSError:
            pass  # it was never switched off there


def _forget(winreg, key) -> None:
    try:
        winreg.DeleteValue(key, _NAME)
    except FileNotFoundError:
        pass


def open_file(path: Path) -> None:
    """Open a file or folder with the program the user has for it."""
    if os.name == "nt":
        os.startfile(path)
    else:
        import subprocess

        subprocess.Popen(["/usr/bin/open" if MAC else "xdg-open", str(path)])
