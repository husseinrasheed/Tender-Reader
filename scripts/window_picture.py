"""Saves a picture of the window with invented tenders. For Linux, with a display.

Windows joins and orders Arabic letters by itself. Tk on Linux does not, so this script does
it for the picture. The app does not need it."""

import subprocess
import sys
import tkinter
from tkinter import ttk

import arabic_reshaper
from bidi.algorithm import get_display

from tender_reader import window as window_module


def readable(text: str) -> str:
    return "\n".join(get_display(arabic_reshaper.reshape(line), base_dir="L") for line in str(text).split("\n"))


def shaped(widget: type) -> None:
    options = widget._options

    def changed(self, cnf, kw=None):
        if isinstance(cnf, dict) and "text" in cnf:
            cnf = {**cnf, "text": readable(cnf["text"])}
        if isinstance(kw, dict) and "text" in kw:
            kw = {**kw, "text": readable(kw["text"])}
        return options(self, cnf, kw)

    widget._options = changed


class NoLink(window_module.Link):
    def start(self) -> None:
        pass


def tender(name: str, **more) -> dict:
    return {"name": name, "ready": True, "failed": [], "state": "done", "card": "done", "file": "", "page": 0, "pages": 0} | more


shaped(tkinter.Label)
link = NoLink()
window = window_module.Window(link, None)
if len(sys.argv) > 2:
    ttk.Style(window.root).theme_use(sys.argv[2])
link.news.put({"root": "/Tenders", "paused": False, "stopping": False, "shows": 0, "last": 0, "messages": [], "tenders": [
    tender("HARBOR", failed=[["locked.pdf", "The file is password-protected."]]),
    tender("محطة ضخ الزرقاء", ready=False, state="reading", file="الشروط الخاصة.pdf", page=3, pages=40, fraction=0.4, left=290.0,
           card="waiting", card_left=400.0),
    tender("خط ناقل إربد 2027", card="writing", card_done=2, card_parts=5, card_left=240.0, card_held=""),
    tender("Wadi Rayan", card="basic", card_reason="Ollama is not running."),
]})
for _ in range(40):
    window.root.update()
    window.root.after(20)
window.root.geometry("+0+0")
for _ in range(20):
    window.root.update()
    window.root.after(20)
subprocess.run(["import", "-window", str(window.root.winfo_id()), sys.argv[1]], check=True)
