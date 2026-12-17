"""Test doubles: no API key or network needed."""
from __future__ import annotations

import hashlib
import math
import re
from types import SimpleNamespace

from rag.embeddings import EmbeddingError


class FakeEmbedder:
    """Deterministic bag-of-words hashing embedder (similar texts -> similar vectors)."""

    def __init__(self, dim: int = 128, fail: bool = False) -> None:
        self.dim = dim
        self.name = f"fake:{dim}"
        self.fail = fail
        self.calls = 0
        self.texts_embedded = 0

    def embed(self, texts, task):
        self.calls += 1
        if self.fail:
            raise EmbeddingError("fake embedder is down; using keyword (BM25) retrieval only.")
        self.texts_embedded += len(texts)
        out = []
        for t in texts:
            v = [0.0] * self.dim
            for w in re.findall(r"[a-z0-9]+", t.lower()):
                v[int(hashlib.md5(w.encode()).hexdigest(), 16) % self.dim] += 1.0
            n = math.sqrt(sum(x * x for x in v)) or 1.0
            out.append([x / n for x in v])
        return out


class FakeGenaiClient:
    """Mimics google-genai: client.models.embed_content(model=, contents=, config=)."""

    def __init__(self, dim: int = 8, fail_times: int = 0, always_fail: bool = False) -> None:
        self.dim = dim
        self.fail_times = fail_times
        self.always_fail = always_fail
        self.requests = []
        self.models = self

    def embed_content(self, model, contents, config):
        self.requests.append({"model": model, "n": len(contents), "config": config})
        if self.always_fail or self.fail_times > 0:
            self.fail_times -= 1
            raise ConnectionError("503 from fake server")
        return SimpleNamespace(embeddings=[SimpleNamespace(values=[float(len(t) % 7 + 1)] * self.dim)
                                           for t in contents])


class FakeLLM:
    """Answers the batched prompt without any API.

    By default every candidate gets a well-formed, verifiable finding:
    its own pattern, the first retrieved guideline id, the element text as quote.
    `edit` maps a candidate's rule label (or candidate id) to a function that
    changes that item, to simulate hallucinations and bad wording.
    """

    def __init__(self, edit=None, fail: bool = False, bad_shape: bool = False, extra_items=None) -> None:
        self.name = "fake-llm"
        self.edit = edit or {}
        self.fail = fail
        self.bad_shape = bad_shape
        self.extra_items = extra_items or []
        self.calls = 0
        self.api_calls = 0
        self.cache_hits = 0
        self.prompts = []
        self.systems = []

    def generate_json(self, system, prompt, schema):
        from rag.llm import LLMError
        from rag.prompts import extract_payload

        self.calls += 1
        self.api_calls += 1
        self.prompts.append(prompt)
        self.systems.append(system)
        if self.fail:
            raise LLMError("fake LLM is down; findings are marked unexplained.")
        if self.bad_shape:
            return {"answer": "no findings key"}
        items = []
        for c in extract_payload(prompt)["candidates"]:
            g = c["retrieved"]["guidelines"]
            item = {
                "candidate_id": c["candidate_id"],
                "pattern": c["rule_label"],
                "confidence": 0.8,
                "explanation": "The retrieved guideline text describes this kind of element, so this is a "
                               "possible dark pattern that needs review.",
                "guideline_chunk_ids": [g[0]["id"]] if g else [],
                "page_quote": c["element_text"][:120],
                "user_advice": "Check this before you pay.",
            }
            fn = self.edit.get(c["candidate_id"]) or self.edit.get(c["rule_label"])
            if fn is not None:
                item = fn(dict(item))
            if item is not None:
                items.append(item)
        return {"findings": items + list(self.extra_items)}
