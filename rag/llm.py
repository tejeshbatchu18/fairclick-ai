"""Gemini JSON calls with disk cache and retry.

GEMINI_API_KEY comes from the environment (or .env) only and is never
printed, logged or put in error messages. Model: $FAIRCLICK_LLM_MODEL
(default below). Model names on the free tier change over time; if the
default stops working, set FAIRCLICK_LLM_MODEL to a current Flash model.
"""
from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Callable, Optional, Protocol

from rag.apierrors import RETRYABLE_CODES, describe, retry_after, status_code
from rag.cache import DiskCache, content_hash
from rag.embeddings import load_env_file

log = logging.getLogger(__name__)

DEFAULT_MODEL = "gemini-3.8-flash"
DEFAULT_FALLBACKS = "gemini-3.5-flash,gemini-2.5-flash"
"""Tried in order when the main model is overloaded (503), rate-limited (429) or not found (404).
Override with FAIRCLICK_LLM_FALLBACKS (comma-separated; empty = no fallback)."""
FALLBACK_CODES = {404, 429, 500, 502, 503, 504}


class LLMError(RuntimeError):
    """The LLM could not produce a usable answer. Never contains secrets."""


class LLM(Protocol):
    """Anything that answers a prompt with a JSON object."""

    name: str

    def generate_json(self, system: str, prompt: str, schema: dict) -> dict:
        ...


class GeminiLLM:
    """One Gemini generate_content call returning parsed JSON; temperature 0."""

    def __init__(self, api_key: Optional[str] = None, model: Optional[str] = None, client: Any = None,
                 max_retries: int = 3, base_delay: float = 2.0, sleep: Callable[[float], None] = time.sleep,
                 fallbacks: Optional[list[str]] = None) -> None:
        self.model = model or os.environ.get("FAIRCLICK_LLM_MODEL", DEFAULT_MODEL)
        if fallbacks is None:
            fallbacks = [m.strip() for m in os.environ.get("FAIRCLICK_LLM_FALLBACKS", DEFAULT_FALLBACKS).split(",")]
        self.models = [self.model] + [m for m in fallbacks if m and m != self.model]
        self.last_model: Optional[str] = None
        self.skipped: dict[str, str] = {}
        """model -> reason; models given up on for the rest of this run."""
        self.name = f"gemini:{self.model}"
        self.max_retries = max_retries
        self.base_delay = base_delay
        self._sleep = sleep
        if client is None:
            key = api_key or os.environ.get("GEMINI_API_KEY")
            if not key:
                raise LLMError("GEMINI_API_KEY is not set; findings are rule-based and marked unexplained.")
            try:
                from google import genai
            except ImportError as exc:
                raise LLMError("google-genai is not installed; findings are marked unexplained.") from exc
            client = genai.Client(api_key=key)
        self._client = client
        self.calls = 0

    def _config(self, system: str, schema: dict) -> Any:
        cfg = {"system_instruction": system, "response_mime_type": "application/json",
               "response_json_schema": schema, "temperature": 0.0}
        try:
            from google.genai import types
            return types.GenerateContentConfig(**cfg)
        except ImportError:
            return cfg

    def generate_json(self, system: str, prompt: str, schema: dict) -> dict:
        """Try the main model, then each fallback. A model that runs out of quota, is missing or stays
        overloaded is skipped for the rest of this run (so later pages don't wait on it again)."""
        errors = []
        for i, model in enumerate(self.models):
            if model in self.skipped:
                errors.append(f"{model}: skipped ({self.skipped[model]})")
                continue
            try:
                data = self._generate_with(model, system, prompt, schema, retries=self.max_retries if i == 0 else 1)
                self.last_model = model
                if i:
                    log.warning("LLM answered by fallback model %s", model)
                return data
            except _ModelUnavailable as exc:
                reason = str(exc)
                self.skipped[model] = reason[:120]
                log.warning("Skipping model %s for the rest of this run: %s", model, reason)
                errors.append(f"{model}: {reason}")
        raise LLMError("LLM unavailable (" + "; ".join(errors) + "). Try later, or check FAIRCLICK_LLM_MODEL / "
                       "FAIRCLICK_LLM_FALLBACKS (python check_gemini.py lists your models). "
                       "Findings are marked unexplained.")

    def _generate_with(self, model: str, system: str, prompt: str, schema: dict, retries: int) -> dict:
        last = "unknown error"
        last_code: Optional[int] = None
        for attempt in range(retries + 1):
            try:
                self.calls += 1
                resp = self._client.models.generate_content(model=model, contents=prompt,
                                                            config=self._config(system, schema))
                data = json.loads(resp.text or "")
                if not isinstance(data, dict):
                    raise ValueError("top-level JSON is not an object")
                return data
            except (ValueError, TypeError) as exc:  # bad JSON: worth one more try
                last, last_code = f"invalid JSON ({type(exc).__name__})", None
                delay = self.base_delay * (2 ** attempt)
            except Exception as exc:  # noqa: BLE001 - SDK and network errors
                last_code = status_code(exc)
                last = describe(exc)
                if last_code == 404:
                    raise _ModelUnavailable(last) from None
                if last_code is not None and last_code not in RETRYABLE_CODES:
                    raise LLMError(f"LLM request failed ({last}). Findings are marked unexplained.") from None
                delay = (retry_after(exc) or self.base_delay * 5 * (attempt + 1)) if last_code == 429 \
                    else self.base_delay * (2 ** attempt)
            if attempt < retries:
                log.warning("LLM call to %s failed (%s); retrying in %.1fs", model, last, delay)
                self._sleep(delay)
        if last_code in FALLBACK_CODES:
            raise _ModelUnavailable(last)
        raise LLMError(f"LLM failed after {retries + 1} attempts ({last}). Findings are marked unexplained.")


class _ModelUnavailable(Exception):
    """This model is overloaded, rate-limited or missing; try the next one."""


class CachedLLM:
    """Same (model, system, prompt, schema) is answered from disk, never re-sent."""

    def __init__(self, inner: LLM, cache: Optional[DiskCache] = None) -> None:
        self.inner = inner
        self.name = inner.name
        self.cache = cache or DiskCache(namespace="llm")
        self.api_calls = 0
        self.cache_hits = 0

    def generate_json(self, system: str, prompt: str, schema: dict) -> dict:
        key = content_hash(self.name, system, prompt, json.dumps(schema, sort_keys=True))
        hit = self.cache.get(key)
        if isinstance(hit, dict):
            self.cache_hits += 1
            return hit
        self.api_calls += 1
        data = self.inner.generate_json(system, prompt, schema)
        self.cache.set(key, data)
        return data


def default_llm() -> tuple[Optional[CachedLLM], Optional[str]]:
    """Cached Gemini LLM, or (None, reason)."""
    load_env_file()
    try:
        return CachedLLM(GeminiLLM()), None
    except LLMError as exc:
        return None, str(exc)
