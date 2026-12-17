"""Text embeddings via the Gemini API, with disk cache and retry.

GEMINI_API_KEY is read from the environment only. It is never printed,
logged or included in error messages. If the key is missing or the API
keeps failing, callers fall back to BM25-only retrieval.
"""
from __future__ import annotations

import logging
import math
import os
import time
from typing import Any, Callable, Optional, Protocol

from rag.apierrors import RETRYABLE_CODES, describe, retry_after, status_code
from rag.cache import DiskCache, content_hash

log = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-embedding-001"
DEFAULT_DIM = 768
BATCH_SIZE = int(os.environ.get("FAIRCLICK_EMBED_BATCH", "50"))
RATE_LIMIT_WAIT = 20.0
"""Default wait after a 429 when Google does not say how long (free-tier limits are per minute)."""
DOC_TASK = "RETRIEVAL_DOCUMENT"
QUERY_TASK = "RETRIEVAL_QUERY"


class EmbeddingError(RuntimeError):
    """Embeddings are unavailable. The message never contains secrets."""


class Embedder(Protocol):
    """Anything that turns texts into vectors."""

    name: str

    def embed(self, texts: list[str], task: str) -> list[list[float]]:
        ...


def l2_normalize(vec: list[float]) -> list[float]:
    """Unit-length copy (zero vectors stay zero)."""
    n = math.sqrt(sum(v * v for v in vec))
    return [v / n for v in vec] if n else list(vec)


class GeminiEmbedder:
    """Gemini embeddings with batching and exponential backoff."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None, dim: int = DEFAULT_DIM,
                 client: Any = None, max_retries: int = 3, base_delay: float = 1.0,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.model = model or os.environ.get("FAIRCLICK_EMBED_MODEL", DEFAULT_MODEL)
        self.dim = dim
        self.name = f"gemini:{self.model}:{dim}"
        self.max_retries = max_retries
        self.base_delay = base_delay
        self._sleep = sleep
        if client is None:
            key = api_key or os.environ.get("GEMINI_API_KEY")
            if not key:
                raise EmbeddingError("GEMINI_API_KEY is not set; using keyword (BM25) retrieval only.")
            try:
                from google import genai
            except ImportError as exc:
                raise EmbeddingError("google-genai is not installed; using keyword (BM25) retrieval only.") from exc
            client = genai.Client(api_key=key)
        self._client = client
        self.calls = 0

    def _config(self, task: str) -> Any:
        try:
            from google.genai import types
            return types.EmbedContentConfig(task_type=task, output_dimensionality=self.dim)
        except ImportError:  # fake clients in tests
            return {"task_type": task, "output_dimensionality": self.dim}

    def _call(self, batch: list[str], task: str) -> list[list[float]]:
        last: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                self.calls += 1
                resp = self._client.models.embed_content(model=self.model, contents=batch, config=self._config(task))
                vecs = [list(e.values) for e in resp.embeddings]
                if len(vecs) != len(batch):
                    raise EmbeddingError("embedding count mismatch")
                return [l2_normalize(v) for v in vecs]
            except EmbeddingError:
                raise
            except Exception as exc:  # noqa: BLE001 - SDK raises many types
                last = exc
                code = status_code(exc)
                if code is not None and code not in RETRYABLE_CODES:
                    raise EmbeddingError(f"Embedding API error ({describe(exc)}). "
                                         "Using keyword (BM25) retrieval only.") from None
                if attempt < self.max_retries:
                    if code == 429:
                        delay = retry_after(exc) or RATE_LIMIT_WAIT * self.base_delay * (attempt + 1)
                    else:
                        delay = self.base_delay * (2 ** attempt)
                    log.warning("embedding call failed (%s); retrying in %.1fs", describe(exc), delay)
                    self._sleep(delay)
        raise EmbeddingError(f"Embedding API failed after {self.max_retries + 1} attempts "
                             f"({describe(last) if last else 'unknown'}); using keyword (BM25) retrieval only.")

    def embed(self, texts: list[str], task: str) -> list[list[float]]:
        out: list[list[float]] = []
        for i in range(0, len(texts), BATCH_SIZE):
            out.extend(self._call(texts[i:i + BATCH_SIZE], task))
        return out


class CachedEmbedder:
    """Wraps an embedder; each (model, task, text) is embedded at most once, ever."""

    def __init__(self, inner: Embedder, cache: Optional[DiskCache] = None) -> None:
        self.inner = inner
        self.name = inner.name
        self.cache = cache or DiskCache(namespace="embeddings")

    def embed(self, texts: list[str], task: str) -> list[list[float]]:
        keys = [content_hash(self.name, task, t) for t in texts]
        out: list[Optional[list[float]]] = [self.cache.get(k) for k in keys]
        missing = sorted({i for i, v in enumerate(out) if v is None}, key=lambda i: i)
        if missing:
            uniq: dict[str, int] = {}
            for i in missing:
                uniq.setdefault(texts[i], len(uniq))
            vecs = self.inner.embed(list(uniq), task)
            for i in missing:
                v = vecs[uniq[texts[i]]]
                self.cache.set(keys[i], v)
                out[i] = v
        return [v for v in out if v is not None]


def load_env_file() -> None:
    """Load .env if python-dotenv is installed. Existing environment variables win."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(override=False)


def default_embedder() -> tuple[Optional[Embedder], Optional[str]]:
    """Cached Gemini embedder, or (None, reason) when unavailable.

    Set FAIRCLICK_EMBEDDINGS=off to keep all page text local (BM25 only).
    """
    load_env_file()
    if os.environ.get("FAIRCLICK_EMBEDDINGS", "").lower() in ("off", "0", "false", "no"):
        return None, "Embeddings turned off (FAIRCLICK_EMBEDDINGS=off); using keyword (BM25) retrieval only."
    try:
        return CachedEmbedder(GeminiEmbedder()), None
    except EmbeddingError as exc:
        return None, str(exc)
