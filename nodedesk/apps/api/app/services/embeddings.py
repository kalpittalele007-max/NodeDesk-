"""Embedding providers for the knowledge base.

`stub` is a deterministic hashing bag-of-words embedder: the same words always
land in the same dimensions, so similarity works offline and in tests.
`openai` calls the embeddings API with the configured key.
"""
from __future__ import annotations

import hashlib
import math
import re

from ..config import get_settings

STUB_DIM = 384
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class EmbeddingError(RuntimeError):
    pass


class StubEmbedder:
    name = "stub"

    def embed(self, texts: list[str]) -> list[list[float]]:
        return [self._embed_one(t) for t in texts]

    @staticmethod
    def _embed_one(text: str) -> list[float]:
        vec = [0.0] * STUB_DIM
        for token in _TOKEN_RE.findall(text.lower()):
            digest = hashlib.sha256(token.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % STUB_DIM
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[index] += sign
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0:
            return vec
        return [v / norm for v in vec]


class OpenAIEmbedder:
    name = "openai"

    def __init__(self, api_key: str, model: str, timeout: float = 30.0):
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def embed(self, texts: list[str]) -> list[list[float]]:
        import httpx

        if not self.api_key:
            raise EmbeddingError("OPENAI_API_KEY is not configured")
        resp = httpx.post(
            "https://api.openai.com/v1/embeddings",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={"model": self.model, "input": texts},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        body = resp.json()
        data = sorted(body["data"], key=lambda d: d["index"])
        return [item["embedding"] for item in data]


def get_embedder():
    settings = get_settings()
    if settings.embedding_provider == "openai":
        return OpenAIEmbedder(settings.openai_api_key, settings.embedding_model)
    return StubEmbedder()


def vector_literal(vector: list[float]) -> str:
    """pgvector text literal: '[0.1,0.2,...]'."""
    return "[" + ",".join(f"{v:.6f}" for v in vector) + "]"
