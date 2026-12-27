import sys
from pathlib import Path

import numpy as np
import pytest

from tender_reader import store as store_module
from tender_reader.records import Block, FileResult, PageRecord
from tender_reader.store import TenderStore

sys.path.insert(0, str(Path(__file__).parent.parent / "connector"))


class FakeEmbedder:
    """Gives every text the same vector, so only the keyword search decides."""

    name = "fake"

    def passages(self, texts):
        return np.ones((len(texts), 4), dtype=np.float32) / 2

    def query(self, text):
        return np.ones(4, dtype=np.float32) / 2


@pytest.fixture(autouse=True)
def own_data(tmp_path, monkeypatch):
    """No test may touch the real index, settings or running service."""
    monkeypatch.setattr(store_module, "index_dir", lambda: tmp_path / "index")
    for module in ("client", "settings", "progress", "system"):
        monkeypatch.setattr(f"tender_reader.{module}.data_dir", lambda: tmp_path)


def words(text):
    return len(text.split())


@pytest.fixture
def make():
    """make(name, {file: [blocks or texts]}): a tender without reading any file."""
    stores = []

    def build(name, files, method="text", ready=True, folder=""):
        store = TenderStore.create(name, "fake")
        stores.append(store)
        for file, content in files.items():
            blocks = [b if isinstance(b, Block) else Block("text", i, b) for i, b in enumerate(content, start=1)]
            pages = [PageRecord(file, n, method, 0.9) for n in sorted({b.page for b in blocks})]
            store.save(FileResult(file, f"sha-{file}", "ok", pages=pages, blocks=blocks), words, FakeEmbedder())
        store.set_meta("folder", str(folder))
        if ready:
            store.set_meta("ready", "yes")
        return store

    yield build
    for store in stores:
        store.close()
