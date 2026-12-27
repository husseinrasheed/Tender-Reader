"""The two search models, run with ONNX Runtime on the CPU."""

import os
from pathlib import Path

import numpy as np

from .paths import models_dir

# Pinned to exact commits, so every laptop gets the same files.
EMBEDDER = ("intfloat/multilingual-e5-small", "614241f622f53c4eeff9890bdc4f31cfecc418b3", "onnx/model.onnx")
RERANKER = ("cross-encoder/mmarco-mMiniLMv2-L12-H384-v1", "1427fd652930e4ba29e8149678df786c240d8825", "onnx/model_quint8_avx2.onnx")
MAX_TOKENS = 512  # both models' limit


class ModelsMissing(Exception):
    """Raised with a message that tells the user what to run."""


def folder(repo: str) -> Path:
    return models_dir() / repo.replace("/", "--")


def download(spec: tuple[str, str, str]) -> None:
    from huggingface_hub import snapshot_download

    repo, revision, weights = spec
    snapshot_download(repo, revision=revision, allow_patterns=[weights, "tokenizer.json"], local_dir=folder(repo))


class _Onnx:
    def __init__(self, spec: tuple[str, str, str], threads: int):
        import onnxruntime
        from tokenizers import Tokenizer

        repo, _, weights = spec
        path = folder(repo) / weights
        if not path.is_file():
            raise ModelsMissing("The search models are not installed. Run install.ps1 again, or: tender-reader download-models")
        self.tokenizer = Tokenizer.from_file(str(folder(repo) / "tokenizer.json"))
        self.tokenizer.enable_truncation(MAX_TOKENS)
        pad = self.tokenizer.token_to_id("<pad>")
        self.tokenizer.enable_padding(pad_id=pad, pad_token="<pad>")
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads
        # Waiting threads sleep instead of keeping the processor busy.
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.session = onnxruntime.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def run(self, texts: list, batch: int) -> list[tuple[np.ndarray, np.ndarray]]:
        """(output, attention mask) per batch, longest texts together to save padding."""
        results = []
        for start in range(0, len(texts), batch):
            encoded = self.tokenizer.encode_batch(texts[start : start + batch])
            feed = {
                "input_ids": np.array([e.ids for e in encoded], dtype=np.int64),
                "attention_mask": np.array([e.attention_mask for e in encoded], dtype=np.int64),
                "token_type_ids": np.array([e.type_ids for e in encoded], dtype=np.int64),
            }
            output = self.session.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            results.append((output, feed["attention_mask"]))
        return results


def _longest_first(texts: list) -> list[int]:
    return sorted(range(len(texts)), key=lambda i: -len(texts[i][1] if isinstance(texts[i], tuple) else texts[i]))


class Embedder:
    def __init__(self, threads: int = 4, spec: tuple[str, str, str] = EMBEDDER):
        self.name = "/".join(spec)  # stored with the vectors, which only fit this model
        self._model = _Onnx(spec, threads)

    def passages(self, texts: list[str]) -> np.ndarray:
        return self._embed([f"passage: {t}" for t in texts])

    def query(self, text: str) -> np.ndarray:
        return self._embed([f"query: {text}"])[0]

    def _embed(self, texts: list[str]) -> np.ndarray:
        order = _longest_first(texts)
        vectors = np.zeros((len(texts), 384), dtype=np.float32)
        done = 0
        for hidden, mask in self._model.run([texts[i] for i in order], batch=8):
            weights = mask[..., None].astype(np.float32)
            mean = (hidden * weights).sum(axis=1) / weights.sum(axis=1)
            mean /= np.linalg.norm(mean, axis=1, keepdims=True)
            vectors[order[done : done + len(mean)]] = mean
            done += len(mean)
        return vectors


class Reranker:
    def __init__(self, threads: int = 4, spec: tuple[str, str, str] = RERANKER):
        self._model = _Onnx(spec, threads)

    def scores(self, question: str, texts: list[str]) -> np.ndarray:
        pairs = [(question, t) for t in texts]
        order = _longest_first(pairs)
        scores = np.zeros(len(texts), dtype=np.float32)
        outputs = [out for out, _ in self._model.run([pairs[i] for i in order], batch=5)]
        scores[order] = np.concatenate(outputs)[:, 0]
        return scores


def token_counter():
    """Count tokens the way the embedder does, without loading the model itself."""
    from tokenizers import Tokenizer

    path = folder(EMBEDDER[0]) / "tokenizer.json"
    if not path.is_file():
        raise ModelsMissing("The search models are not installed. Run install.ps1 again, or: tender-reader download-models")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    tokenizer = Tokenizer.from_file(str(path))
    return lambda text: len(tokenizer.encode(text, add_special_tokens=False).ids)
