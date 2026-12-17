"""Text embedders. The default runs locally; OpenAI and a lexical fallback are optional."""

import hashlib
import json
import math
import os
import re
import threading
import urllib.request
from typing import Protocol

_STOP = frozenset(
    """
    a an the is are was were be been being to of and or for in on with when
    that this it i my me we you your our do does did can so but if as at from
    by into over
    """.split()
)


class Embedder(Protocol):
    def embed(self, texts: list[str]) -> list[list[float]]:
        """Return one L2-friendly vector per text, in order."""


def cosine(left: list[float], right: list[float]) -> float:
    if len(left) != len(right):
        raise ValueError("vectors have different dimensions")
    dot = 0.0
    left_norm = 0.0
    right_norm = 0.0
    for x_val, y_val in zip(left, right):
        dot += x_val * y_val
        left_norm += x_val * x_val
        right_norm += y_val * y_val
    if left_norm == 0.0 or right_norm == 0.0:
        return 0.0
    return dot / math.sqrt(left_norm * right_norm)


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    kept: list[str] = []
    for word in words:
        if word in _STOP or len(word) < 2:
            continue
        if len(word) > 4 and word.endswith("es"):
            word = word[:-2]
        elif len(word) > 3 and word.endswith("s"):
            word = word[:-1]
        kept.append(word)
    return kept


class LexicalEmbedder:
    """Hashed term vector. Identical wording scores high; paraphrases often do not.

    shortcut: bag-of-words hashing, switch providers when phrasing drifts from the spec.
    """

    def __init__(self, dimensions: int = 256) -> None:
        self.dimensions = dimensions

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [_hash_embed(text, self.dimensions) for text in texts]


def _hash_embed(text: str, dimensions: int) -> list[float]:
    vector = [0.0] * dimensions
    tokens = _tokens(text)
    features = list(tokens)
    features.extend(f"{left}_{right}" for left, right in zip(tokens, tokens[1:]))
    for feature in features:
        digest = hashlib.sha256(feature.encode()).digest()
        hashed = int.from_bytes(digest[:8], "little")
        index = hashed % dimensions
        sign = 1.0 if (hashed >> 8) & 1 else -1.0
        vector[index] += sign
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0.0:
        return vector
    return [value / norm for value in vector]


class FastEmbedder:
    """Local BGE-small (or another fastembed model). The first call downloads weights."""

    def __init__(self, model_name: str) -> None:
        self.model_name = model_name
        self._model = None
        self._lock = threading.Lock()

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        with self._lock:
            if self._model is None:
                from fastembed import TextEmbedding

                self._model = TextEmbedding(model_name=self.model_name)
            vectors: list[list[float]] = []
            for vector in self._model.embed(texts):
                vectors.append([float(value) for value in vector])
            return vectors


class OpenAIEmbedder:
    def __init__(self, model_name: str, api_key: str | None = None) -> None:
        self.model_name = model_name
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY", "")
        if not self.api_key:
            raise RuntimeError(
                "OPENAI_API_KEY is not set. Use embedding.provider fastembed to run locally."
            )

    def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        body = json.dumps({"model": self.model_name, "input": texts}).encode()
        request = urllib.request.Request(
            "https://api.openai.com/v1/embeddings",
            data=body,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            payload = json.load(response)
        rows = sorted(payload["data"], key=lambda row: row["index"])
        return [row["embedding"] for row in rows]


def make_embedder(provider: str, model: str, dimensions: int) -> Embedder:
    if provider == "lexical":
        return LexicalEmbedder(dimensions)
    if provider == "openai":
        return OpenAIEmbedder(model)
    if provider == "fastembed":
        return FastEmbedder(model)
    raise ValueError(f"unknown embedding provider {provider!r}")
