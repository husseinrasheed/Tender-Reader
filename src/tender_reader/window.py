"""The window, the tray icon and the Windows notifications. It starts the service, asks it
how things are once a second, and never touches a tender or a model itself.
"""

import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

from . import client
from .paths import data_dir

EVERY = 1.0  # seconds between two looks
STARTING = 120  # seconds the service may need before "still starting" is said
FIRST_STAGE = 0.72  # where on the bar "Ready to search" is

BACK, CARD, LINE = "#f3f4f6", "#ffffff", "#dfe2e7"
TEXT, QUIET, BLUE, GREEN, RED = "#1b1f27", "#5f6774", "#2563eb", "#15803d", "#b42318"


# ---- what to say ----------------------------------------------------------


def duration(seconds: float) -> str:
    if seconds < 50:
        return "less than a minute"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"{max(minutes, 1)} minute{'s' if minutes > 1 else ''}"
    hours, minutes = divmod(5 * round(seconds / 300), 60)
    return f"{hours} hour{'s' if hours > 1 else ''}" + (f" {minutes} minutes" if minutes else "")


def _in(what: str, seconds: float) -> str:
    about = duration(seconds)
    return f"{what} in {'' if about.startswith('less') else 'about '}{about}"


def describe(tender: dict[str, Any], paused: bool) -> tuple[str, str, float]:
    """Headline, detail line and bar position (0 to 1) of one tender."""
    state, ready, card = tender["state"], tender["ready"], tender["card"]
    if state == "done":
        failed = len(tender["failed"])
        lines = [f"{failed} file{'s' if failed > 1 else ''} could not be read"] if failed else []
        if card in ("off", "basic", "done"):
            if card == "basic":
                lines.insert(0, tender["card_reason"])
            return "Fully done" if card == "done" else "Fully done, basic card", "\n".join(lines), 1.0
        done, parts = tender["card_done"], tender["card_parts"]
        if tender["card_held"]:
            lines.append(f"Summary card: {tender['card_held'][0].lower()}{tender['card_held'][1:]}")
        elif card == "waiting":
            lines.append("Summary card: waiting for its turn")
        else:
            lines.append(f"Writing the summary card, part {min(done + 1, parts)} of {parts}")
            lines.append("Fully done: estimating..." if tender["card_left"] is None else _in("Fully done", tender["card_left"]))
        return "Ready to search", "\n".join(lines), FIRST_STAGE + (1 - FIRST_STAGE) * done / parts
    share = tender.get("fraction", 0.0) * FIRST_STAGE
    headline = "Ready to search, adding changes" if ready else "Preparing"
    if state == "copying":
        return headline, "Waiting until all files are copied", share
    if state == "later":
        return headline, "Something was in the way. It will be tried again in a few minutes", share
    if state == "queued":
        return headline if ready else "Waiting", "Paused" if paused else "Starts after the tender before it", share
    where = "Checking the files"
    if tender["file"]:
        where = tender["file"] + (f", page {tender['page']} of {tender['pages']}" if tender["pages"] > 1 else "")
    if paused:
        return headline, f"Paused at {where}" if tender["file"] else "Paused", share
    if tender["left"] is None:
        return headline, f"{where}\nEstimating...", share
    times = _in("New files ready" if ready else "You can start", tender["left"])
    if tender.get("card_left") is not None:
        times += ". " + _in("Fully done", tender["left"] + tender["card_left"])
    return headline, f"{where}\n{times}", share


# ---- the service ----------------------------------------------------------


class Link:
    """Talks to the service from its own thread, so the window never freezes."""

    def __init__(self) -> None:
        self.news: queue.Queue[dict[str, Any]] = queue.Queue()
        self._orders: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._service: subprocess.Popen | None = None
        self._last: int | None = None  # number of the last message shown; None: skip the old ones
        self._up = False
        self._end = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def order(self, command: str, **arguments: Any) -> None:
        self._orders.put((command, arguments))

    def end(self) -> None:
        """Stop the service and wait until it has let go of its files."""
        self._end.set()
        self._thread.join(10)
        client.stop()
        if self._service:
            try:
                self._service.wait(40)
            except subprocess.TimeoutExpired:
                self._service.terminate()

    def launch(self) -> None:
        data_dir().mkdir(parents=True, exist_ok=True)
        command = [str(Path(sys.executable).with_name("python.exe" if os.name == "nt" else "python")), "-m", "tender_reader.cli", "service"]
        with open(log_file(), "w", encoding="utf-8") as log:
            self._service = subprocess.Popen(
                command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                env={**os.environ, "PYTHONUTF8": "1"},  # tender names in Arabic, whatever Windows is set to
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        self._last, self._up = 0, False

    def _run(self) -> None:
        if not client.running():
            self._launch_or_say()
        misses, began = 0, time.monotonic()
        while not self._end.is_set():
            try:
                command, arguments = self._orders.get(timeout=EVERY)
                if command == "launch":
                    misses, began = 0, time.monotonic()
                    self._launch_or_say()
                else:
                    client.ask(command, **arguments)
            except queue.Empty:
                pass
            status = client.ask("status", timeout=10, since=self._last or 0)
            if status and "tenders" in status:
                misses, self._up = 0, True
                if self._last is None:
                    status["messages"] = []
                self._last = status["last"]
                self.news.put(status)
                continue
            misses += 1
            ended = self._service is not None and self._service.poll() is not None
            if ended or (misses > 5 and self._service is None):
                self.news.put({"problem": self._reason()})
                self._service = None
                while not self._end.is_set() and self._orders.empty():
                    self._end.wait(0.3)  # nothing to ask until the user presses Start again
            elif not self._up and time.monotonic() - began > STARTING:
                self.news.put({"slow": True})

    def _launch_or_say(self) -> None:
        try:
            self.launch()
        except OSError as error:
            self.news.put({"problem": f"Tender Reader could not start: {error}"})

    def _reason(self) -> str:
        if self._up or self._service is None:
            return "Tender Reader stopped unexpectedly."
        try:
            lines = [line for line in log_file().read_text(encoding="utf-8", errors="replace").splitlines() if line.strip()]
        except OSError:
            lines = []
        return "Tender Reader could not start." + (f"\n{lines[-1].strip()}" if lines else "")


def log_file() -> Path:
    return data_dir() / "service.log"


# ---- tray and notifications -----------------------------------------------


class Tray:
    """The icon next to the clock. Its thread only puts orders in a queue."""

    def __init__(self, orders: queue.Queue):
        import pystray
        from PIL import Image

        def order(name: str):
            return lambda *_: orders.put(name)

        self._paused = False
        self._icon = pystray.Icon("TenderReader", Image.open(icon_file()), "Tender Reader", pystray.Menu(
            pystray.MenuItem("Open", order("open"), default=True),
            pystray.MenuItem("Pause", order("pause"), checked=lambda _: self._paused),
            pystray.MenuItem("Quit", order("quit")),
        ))
        self._icon.run_detached()

    def tell(self, text: str) -> bool:
        """False when the icon is not there yet; try again later."""
        if not self._icon.visible:
            return False
        self._icon.notify(text if len(text) <= 250 else text[:247] + "...", "Tender Reader")  # Windows takes 255
        return True

    def paused(self, on: bool) -> None:
        if on != self._paused:
            self._paused = on
            self._icon.title = "Tender Reader (paused)" if on else "Tender Reader"
            self._icon.update_menu()

    def stop(self) -> None:
        self._icon.stop()


def icon_file() -> Path:
    return Path(__file__).with_name("icon.ico")


# ---- the window -----------------------------------------------------------


class Window:
    def __init__(self, link: Link, tray_type: type | None):
        import tkinter as tk
        from tkinter import ttk

        self._tk = tk
        self.link = link
        self.orders: queue.Queue[str] = queue.Queue()
        self.root = root = tk.Tk(className="TenderReader")
        self._px = px = root.winfo_fpixels("1i") / 96  # sizes follow the Windows display scale
        root.title("Tender Reader")
        root.configure(bg=BACK)
        root.geometry(f"{round(640 * px)}x{round(560 * px)}")
        root.minsize(round(480 * px), round(320 * px))
        if os.name == "nt":
            root.iconbitmap(default=str(icon_file()))
        family = "Segoe UI" if os.name == "nt" else "DejaVu Sans"
        self._font = {"title": (family, 15, "bold"), "name": (family, 11, "bold"), "text": (family, 9), "small": (family, 8)}
        ttk.Style(root).configure("TButton", font=self._font["text"])

        top = tk.Frame(root, bg=BACK)
        top.pack(fill="x", padx=self._s(20), pady=(self._s(16), self._s(8)))
        self._pause = ttk.Button(top, text="Pause", command=self._toggle)
        self._pause.pack(side="right")
        self._open = ttk.Button(top, text="Open Tenders", command=lambda: self._open_folder(""))
        self._open.pack(side="right", padx=self._s(8))
        tk.Label(top, text="Tenders", font=self._font["title"], bg=BACK, fg=TEXT).pack(side="left")
        self._notice = tk.Label(root, bg=BACK, fg=QUIET, font=self._font["text"], justify="left", anchor="w")
        self._notice.pack(fill="x", padx=self._s(20))
        self._again = ttk.Button(root, text="Start again", command=self._start_again)

        self._area = area = tk.Canvas(root, bg=BACK, highlightthickness=0)
        bar = ttk.Scrollbar(root, orient="vertical", command=area.yview)
        bar.pack(side="right", fill="y")
        area.pack(side="left", fill="both", expand=True, padx=(self._s(20), self._s(12)), pady=self._s(8))
        self._list = tk.Frame(area, bg=BACK)
        inside = area.create_window(0, 0, window=self._list, anchor="nw")
        area.configure(yscrollcommand=bar.set)
        area.bind("<Configure>", lambda e: area.itemconfigure(inside, width=e.width))
        self._list.bind("<Configure>", lambda _: area.configure(scrollregion=area.bbox("all")))
        root.bind_all("<MouseWheel>", self._wheel)

        self._cards: dict[str, Card] = {}
        self._status: dict[str, Any] = {}
        self._untold: list[str] = []
        self._shows: int | None = None
        self.closing = False
        self._say("Starting. This takes some seconds.")
        self._buttons(False)
        self.tray = tray_type(self.orders) if tray_type else None
        root.protocol("WM_DELETE_WINDOW", self._hide if self.tray else self.quit)
        root.after(100, self._tick)

    def _s(self, size: float) -> int:
        return round(size * self._px)

    # ---- once in a while ----

    def _tick(self) -> None:
        try:
            while not self.orders.empty() and not self.closing:
                {"open": self.show, "pause": self._toggle, "quit": self.quit}[self.orders.get()]()
            while not self.link.news.empty() and not self.closing:
                self._take(self.link.news.get())
            while self._untold and self.tray and self.tray.tell(self._untold[0]):
                self._untold.pop(0)
        finally:
            if not self.closing:
                self.root.after(200, self._tick)

    def _take(self, news: dict[str, Any]) -> None:
        if "slow" in news:
            return self._say("Still starting. The first time after a restart can take some minutes.")
        if "problem" in news:
            self._status = {}
            self._show_cards([])
            self._buttons(False)
            self._say(news["problem"], RED)
            self._again.pack(anchor="w", padx=self._s(20), pady=self._s(8), after=self._notice)
            self.show()
            return None
        if news["stopping"]:
            return self.quit()  # an update or the uninstaller wants the files
        if self._shows is not None and news["shows"] != self._shows:
            self.show()
        self._shows = news["shows"]
        self._status = news
        self._untold += news["messages"]
        self._buttons(True)
        self._pause.configure(text="Continue" if news["paused"] else "Pause")
        if self.tray:
            self.tray.paused(news["paused"])
        if news["tenders"]:
            self._say("Paused. Search still works." if news["paused"] else "")
        else:
            self._say(f"No tenders yet. Put each tender in its own folder in:\n{news['root']}")
        self._show_cards(news["tenders"])

    def _show_cards(self, tenders: list[dict[str, Any]]) -> None:
        names = [t["name"] for t in tenders]
        for name in set(self._cards) - set(names):
            self._cards.pop(name).frame.destroy()
        for place, tender in enumerate(tenders):
            card = self._cards.get(tender["name"])
            if card is None:
                card = self._cards[tender["name"]] = Card(self, tender["name"])
            card.frame.grid(row=place, column=0, sticky="ew", pady=(0, self._s(10)))
            card.update(tender, self._status.get("paused", False))
        self._list.columnconfigure(0, weight=1)

    # ---- what the user does ----

    def show(self) -> None:
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _hide(self) -> None:
        self.root.withdraw()
        mark = data_dir() / "window-hidden-once"
        if not mark.exists():
            self._untold.append("Tender Reader keeps running here, next to the clock. Right-click the icon to quit.")
            mark.touch()

    def _toggle(self) -> None:
        if self._status:
            self.link.order("pause", on=not self._status["paused"])

    def retry(self, name: str) -> None:
        self.link.order("retry", tender=name)

    def _open_folder(self, name: str) -> None:
        folder = Path(self._status["root"], name)
        if not folder.is_dir():
            return
        if os.name == "nt":
            os.startfile(folder)
        else:
            subprocess.Popen(["xdg-open", str(folder)])

    def _start_again(self) -> None:
        self._again.pack_forget()
        self._say("Starting. This takes some seconds.")
        self.link.order("launch")

    def quit(self) -> None:
        self.closing = True
        self.root.withdraw()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    # ---- small things ----

    def _say(self, text: str, colour: str = QUIET) -> None:
        self._notice.configure(text=text, fg=colour, wraplength=self._s(560))

    def _buttons(self, on: bool) -> None:
        for button in (self._pause, self._open):
            button.state(["!disabled" if on else "disabled"])

    def _wheel(self, event) -> None:
        if self._list.winfo_height() > self._area.winfo_height():
            self._area.yview_scroll(-1 if event.delta > 0 else 1, "units")


class Card:
    def __init__(self, window: Window, name: str):
        from tkinter import ttk

        tk, s, font = window._tk, window._s, window._font
        self._s = s
        self._shown: Any = None
        self.frame = tk.Frame(window._list, bg=CARD, highlightbackground=LINE, highlightthickness=1, padx=s(14), pady=s(12))
        self.frame.columnconfigure(0, weight=1)
        tk.Label(self.frame, text=name, font=font["name"], bg=CARD, fg=TEXT, anchor="w").grid(row=0, column=0, sticky="ew")
        self._headline = tk.Label(self.frame, font=font["text"], bg=CARD)
        self._headline.grid(row=0, column=1, sticky="e", padx=s(10))
        ttk.Button(self.frame, text="Open folder", command=lambda: window._open_folder(name)).grid(row=0, column=2, sticky="e")
        self._bar = tk.Canvas(self.frame, height=s(28), bg=CARD, highlightthickness=0)
        self._bar.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(s(10), 0))
        self._bar.bind("<Configure>", lambda _: self._draw())
        self._small = font["small"]
        self._share = 0.0
        self._detail = tk.Label(self.frame, font=font["text"], bg=CARD, fg=QUIET, justify="left", anchor="w")
        self._failed = tk.Label(self.frame, font=font["text"], bg=CARD, fg=RED, justify="left", anchor="w")
        self._retry = ttk.Button(self.frame, text="Retry", command=lambda: window.retry(name))
        self.frame.bind("<Configure>", self._wrap)

    def update(self, tender: dict[str, Any], paused: bool) -> None:
        if (tender, paused) == self._shown:
            return
        self._shown = (tender, paused)
        headline, detail, self._share = describe(tender, paused)
        self._headline.configure(text=headline, fg=GREEN if tender["ready"] else BLUE)
        self._place(self._detail, detail, row=2, column=0, columnspan=3, sticky="ew", pady=(self._s(4), 0))
        failed = "\n".join(f"{file}: {reason}" for file, reason in tender["failed"])
        self._place(self._failed, failed, row=3, column=0, columnspan=2, sticky="ew", pady=(self._s(6), 0))
        if tender["state"] == "done" and (tender["failed"] or tender["card"] == "basic"):
            self._retry.grid(row=3, column=2, sticky="ne", pady=(self._s(6), 0))
        else:
            self._retry.grid_remove()
        self._draw()

    @staticmethod
    def _place(label, text: str, **where: Any) -> None:
        label.configure(text=text)
        label.grid(**where) if text else label.grid_remove()

    def _wrap(self, event) -> None:
        self._detail.configure(wraplength=event.width - self._s(32))
        self._failed.configure(wraplength=event.width - self._s(140))

    def _draw(self) -> None:
        bar, s = self._bar, self._s
        wide, high = bar.winfo_width(), s(7)
        first = wide * FIRST_STAGE
        bar.delete("all")
        bar.create_rectangle(0, 0, wide, high, fill=LINE, width=0)
        if self._share > 0:
            bar.create_rectangle(0, 0, wide * self._share, high, fill=GREEN if self._share >= 1 else BLUE, width=0)
        bar.create_rectangle(first - s(1), 0, first + s(1), high, fill=CARD, width=0)
        for x, text, reached in ((first, "Ready to search", self._share >= FIRST_STAGE), (wide, "Fully done", self._share >= 1)):
            bar.create_text(x, high + s(4), text=text, anchor="ne", font=self._small, fill=TEXT if reached else QUIET)


def main() -> int:
    if (client.ask("show") or {}).get("window"):
        return 0  # the first window comes to the front
    if os.name == "nt":
        import ctypes

        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on scaled displays
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("TenderReader")  # its own taskbar icon
    link = Link()
    window = Window(link, Tray if os.name == "nt" else None)
    link.start()
    window.root.mainloop()
    link.end()
    # `window` lives until here on purpose. Tk crashes when another thread cleans it up.
    del window
    return 0


if __name__ == "__main__":
    sys.exit(main())
