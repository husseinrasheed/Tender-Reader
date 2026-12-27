"""User settings, kept as JSON in Tender Reader's own data folder."""

import json
import logging
import os
from dataclasses import asdict, dataclass, fields

from .paths import data_dir

log = logging.getLogger(__name__)


@dataclass
class Settings:
    reranker: bool = True
    tenders_folder: str = ""  # empty means Tenders on the Desktop
    card_model: str = ""  # the Ollama model that writes the summary card; empty means off

    @classmethod
    def load(cls) -> "Settings":
        try:
            stored = json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
            known = {f.name: f.type for f in fields(cls)}
            return cls(**{k: v for k, v in stored.items() if k in known and isinstance(v, known[k])})
        except FileNotFoundError:
            return cls()
        except (ValueError, AttributeError):  # damaged, for example by a power cut
            log.warning("The settings file is damaged. The usual settings are used.")
            return cls()

    def save(self) -> None:
        data_dir().mkdir(parents=True, exist_ok=True)
        target = data_dir() / "settings.json"
        fresh = target.with_suffix(".tmp")  # the running service must never see half a file
        fresh.write_text(json.dumps(asdict(self), indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(fresh, target)
