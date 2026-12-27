"""User settings, kept as JSON in Tender Reader's own data folder."""

import json
from dataclasses import asdict, dataclass, fields

from .paths import data_dir


@dataclass
class Settings:
    reranker: bool = True

    @classmethod
    def load(cls) -> "Settings":
        try:
            stored = json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in stored.items() if k in known})

    def save(self) -> None:
        data_dir().mkdir(parents=True, exist_ok=True)
        (data_dir() / "settings.json").write_text(json.dumps(asdict(self), indent=1), encoding="utf-8")
