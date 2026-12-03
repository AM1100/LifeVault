import logging
import math
import re
from abc import ABC, abstractmethod
from collections import Counter
from hashlib import blake2b
from pathlib import Path
from threading import RLock
from typing import TYPE_CHECKING

from sqlalchemy import select

from app.models.tables import ai_models
from app.search.tokenizer import WORDS, tokenizer

if TYPE_CHECKING:
    import numpy as np

BUILTIN_ID = "local-zh-en-ngram-384"
HAN = re.compile(r"[\u3400-\u9fff]")
BASIC_TOKENS = re.compile(r"[\u3400-\u9fff]|[^\W_\u3400-\u9fff]+|[^\s]", re.UNICODE)
logger = logging.getLogger(__name__)


def normalize(vectors: "np.ndarray") -> "np.ndarray":
    import numpy as np

    vectors = np.asarray(vectors, dtype="<f4")
    norm = np.linalg.norm(vectors, axis=-1, keepdims=True)
    return vectors / np.where(norm > 0, norm, 1)


class TextEmbedder(ABC):
    @abstractmethod
    def embed(self, texts: list[str]) -> "np.ndarray":
        pass


class NgramEmbedder(TextEmbedder):
    def embed(self, texts: list[str]) -> "np.ndarray":
        import numpy as np

        matrix = np.zeros((len(texts), 384), dtype="<f4")
        for row, text in zip(matrix, texts, strict=True):
            terms = Counter(
                word for token in tokenizer().cut(text.casefold()) for word in WORDS.findall(token)
            )
            for word, frequency in terms.items():
                weight = 1 + math.log(frequency)
                features = [(f"w:{word}", 1.4)]
                if HAN.search(word):
                    features.extend((f"h:{char}", 0.65) for char in word)
                wrapped = "^" + word + "$"
                for width in (2, 3):
                    features.extend(
                        (f"g:{wrapped[i : i + width]}", 0.50)
                        for i in range(len(wrapped) - width + 1)
                    )
                for feature, factor in features:
                    value = int.from_bytes(blake2b(feature.encode(), digest_size=8).digest())
                    row[value % 384] += weight * factor * (1 if value >> 63 else -1)
        return normalize(matrix)


class OnnxEmbedder(TextEmbedder):
    def __init__(self, model: Path, vocabulary: Path):
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.vocab = {term: i for i, term in enumerate(vocabulary.read_text().splitlines())}
        self.inputs = {item.name: item for item in self.session.get_inputs()}
        if (
            not {"[PAD]", "[UNK]", "[CLS]", "[SEP]"} <= self.vocab.keys()
            or "input_ids" not in self.inputs
        ):
            raise ValueError("Unsupported ONNX text model or vocabulary.")

    def wordpieces(self, token: str) -> list[int]:
        if token in self.vocab:
            return [self.vocab[token]]
        pieces = []
        start = 0
        if len(token) <= 100:
            while start < len(token):
                for end in range(len(token), start, -1):
                    piece = ("##" if start else "") + token[start:end]
                    if piece in self.vocab:
                        pieces.append(self.vocab[piece])
                        start = end
                        break
                else:
                    return [self.vocab["[UNK]"]]
        return pieces or [self.vocab["[UNK]"]]

    def embed(self, texts: list[str]) -> "np.ndarray":
        import numpy as np

        shape = self.inputs["input_ids"].shape
        width = shape[1] if len(shape) > 1 and isinstance(shape[1], int) else 256
        ids, masks = [], []
        for text in texts:
            pieces = [
                index
                for token in BASIC_TOKENS.findall(text.casefold())
                for index in self.wordpieces(token)
            ][: width - 2]
            encoded = [self.vocab["[CLS]"], *pieces, self.vocab["[SEP]"]]
            ids.append(encoded + [self.vocab["[PAD]"]] * (width - len(encoded)))
            masks.append([1] * len(encoded) + [0] * (width - len(encoded)))
        values = {"input_ids": ids, "attention_mask": masks, "token_type_ids": np.zeros_like(ids)}
        feed = {
            name: np.asarray(
                values[name], dtype=np.int32 if item.type == "tensor(int32)" else np.int64
            )
            for name, item in self.inputs.items()
        }
        output = self.session.run(None, feed)[0]
        return normalize(output[:, 0] if output.ndim == 3 else output)


class TextModels:
    def __init__(self, directory: Path):
        self.directory = directory
        self.lock = RLock()
        self.loaded_id: str | None = None
        self.model: TextEmbedder | None = None

    def files(self, model_id: str) -> tuple[Path, Path] | None:
        if Path(model_id).name != model_id or model_id in {"", ".", ".."}:
            return None
        path = self.directory / model_id
        candidates = path / "model.onnx", path / "vocab.txt"
        if all(
            file.is_file() and file.resolve().is_relative_to(self.directory) for file in candidates
        ):
            return candidates
        return None

    def enabled(self, conn) -> list[str]:
        return list(
            conn.scalars(
                select(ai_models.c.id)
                .where(
                    ai_models.c.model_type == "text_embed",
                    ai_models.c.enabled.is_(True),
                )
                .order_by(ai_models.c.id == BUILTIN_ID, ai_models.c.id)
            )
        )

    def embed(self, model_ids: list[str], texts: list[str]):
        with self.lock:
            for model_id in model_ids:
                try:
                    if self.loaded_id != model_id:
                        files = self.files(model_id) if model_id != BUILTIN_ID else None
                        if files is None and model_id != BUILTIN_ID:
                            continue
                        self.model = (
                            NgramEmbedder() if model_id == BUILTIN_ID else OnnxEmbedder(*files)
                        )
                        self.loaded_id = model_id
                    return model_id, self.model.embed(texts)
                except Exception:
                    logger.warning("An enabled text embedding model could not run.")
                    self.unload(model_id)
        return None

    def unload(self, model_id: str) -> None:
        with self.lock:
            if self.loaded_id == model_id:
                self.loaded_id, self.model = None, None
