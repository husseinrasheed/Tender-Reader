"""How far a tender is and how long it still takes, from speeds measured on this computer only."""

import json
import os
import time
from collections.abc import Callable

from .paths import data_dir

# Older measurements fade once this many units are in, so a new laptop charger or a
# busier day shows up in the estimate. Units are pages, office files, or model calls.
MEMORY = {"text": 200, "ocr": 50, "index": 200, "office": 20, "call": 20}


class Speeds:
    def __init__(self):
        self._seen: dict[str, list[float]] = {}  # kind: units, seconds
        try:
            stored = json.loads((data_dir() / "speeds.json").read_text(encoding="utf-8"))
            self._seen = {k: [float(v[0]), float(v[1])] for k, v in stored.items() if k.split()[0] in MEMORY and v[0] > 0}
        except (OSError, ValueError, TypeError, LookupError, AttributeError):
            pass  # measured again soon

    def add(self, kind: str, units: int, seconds: float) -> None:
        if units <= 0 and kind not in self._seen:
            return
        seen = self._seen.setdefault(kind, [0.0, 0.0])
        seen[0] += units
        seen[1] += seconds
        most = MEMORY[kind.split()[0]]  # model calls are kept for each model: "call qwen3.5:4b"
        if seen[0] > most:
            shrink = most / seen[0]
            seen[0], seen[1] = seen[0] * shrink, seen[1] * shrink

    def save(self) -> None:
        data_dir().mkdir(parents=True, exist_ok=True)
        fresh = data_dir() / "speeds.tmp"
        fresh.write_text(json.dumps(self._seen), encoding="utf-8")
        os.replace(fresh, data_dir() / "speeds.json")

    def time_for(self, work: dict[str, int]) -> float | None:
        """Seconds, or None while any kind of work in it was never measured here."""
        total = 0.0
        for kind, units in work.items():
            if units <= 0:
                continue
            if kind not in self._seen:
                return None
            done, seconds = self._seen[kind]
            total += units * seconds / done
        return total


class Work:
    """One tender being prepared."""

    def __init__(self, speeds: Speeds, clock: Callable[[], float] = time.monotonic):
        self.speeds = speeds
        self.file = ""  # empty while the files are only being checked
        self.page = self.pages = 0
        self._clock = clock
        self._left: dict[str, dict[str, int]] = {}  # file: units still to do
        self._total = 0
        self._planned = False
        self._mark = clock()

    def expect(self, file: str, plan: dict[str, int]) -> None:
        pages = plan.get("text", 0) + plan.get("ocr", 0)
        self._left[file] = {**plan, "index": pages}
        self._total += self._units(self._left[file])

    def planned(self) -> None:
        self._planned = True

    def reading(self, file: str, page: int, pages: int) -> None:
        self.file, self.page, self.pages = file, page, pages

    def did(self, kind: str, units: int, seconds: float) -> None:
        self.speeds.add(kind, units, seconds)
        left = self._left.get(self.file, {})
        if kind == "ocr" and left.get("ocr", 0) < units and left.get("text"):
            kind = "text"  # planned as text, but had to be scanned after all
        left[kind] = max(left.get(kind, 0) - units, 0)
        self._mark = self._clock()

    def finished(self, file: str) -> None:
        self._left.pop(file, None)
        self._mark = self._clock()

    def resumed(self) -> None:
        self._mark = self._clock()

    @staticmethod
    def _units(left: dict[str, int]) -> int:
        return sum(units for kind, units in left.items() if kind != "index")

    def fraction(self) -> float:
        """Share of the pages done. Never quite 1: only the finished index is that."""
        if not self._planned or not self._total:
            return 0.0
        left = sum(self._units(units) for units in list(self._left.values()))
        return min(1 - left / self._total, 0.99)

    def left(self) -> float | None:
        if not self._planned:
            return None
        together: dict[str, int] = {}
        for units in list(self._left.values()):
            for kind, count in list(units.items()):
                together[kind] = together.get(kind, 0) + count
        seconds = self.speeds.time_for(together)
        return None if seconds is None else max(seconds - (self._clock() - self._mark), 1.0)
