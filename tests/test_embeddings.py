"""Embeddings: no key -> clean fallback, batching, retry with backoff, disk cache, no secrets leaked."""
from __future__ import annotations

import logging

import pytest

from rag.cache import DiskCache, content_hash
from rag.embeddings import (BATCH_SIZE, DOC_TASK, QUERY_TASK, CachedEmbedder, EmbeddingError,
                            GeminiEmbedder, default_embedder)
from tests.fakes import FakeEmbedder, FakeGenaiClient

SECRET = "AIza-TEST-SECRET-123"


def test_missing_key_is_a_clean_error(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(EmbeddingError, match="GEMINI_API_KEY is not set"):
        GeminiEmbedder()
    emb, reason = default_embedder()
    assert emb is None and "BM25" in reason


def test_batches_and_normalizes():
    client = FakeGenaiClient(dim=4)
    emb = GeminiEmbedder(client=client, dim=4)
    vecs = emb.embed([f"text {i}" for i in range(BATCH_SIZE * 2 + 5)], DOC_TASK)
    assert [r["n"] for r in client.requests] == [BATCH_SIZE, BATCH_SIZE, 5]
    assert all(abs(sum(x * x for x in v) - 1.0) < 1e-6 for v in vecs)
    cfg = client.requests[0]["config"]
    assert getattr(cfg, "task_type", None) == DOC_TASK and getattr(cfg, "output_dimensionality", None) == 4


def test_retry_with_backoff_then_success():
    slept = []
    emb = GeminiEmbedder(client=FakeGenaiClient(fail_times=2), sleep=slept.append, base_delay=1.0)
    assert len(emb.embed(["a"], QUERY_TASK)) == 1
    assert slept == [1.0, 2.0]


def test_gives_up_without_leaking_key(monkeypatch, caplog):
    monkeypatch.setenv("GEMINI_API_KEY", SECRET)
    emb = GeminiEmbedder(client=FakeGenaiClient(always_fail=True), sleep=lambda s: None, max_retries=3)
    with caplog.at_level(logging.DEBUG):
        with pytest.raises(EmbeddingError) as err:
            emb.embed(["a"], QUERY_TASK)
    assert emb.calls == 4
    assert SECRET not in str(err.value) and SECRET not in caplog.text


def test_cache_embeds_each_text_once(tmp_path):
    inner = FakeEmbedder()
    emb = CachedEmbedder(inner, DiskCache(tmp_path, "emb"))
    a = emb.embed(["one", "two", "one"], DOC_TASK)
    assert inner.texts_embedded == 2 and a[0] == a[2]
    b = emb.embed(["two", "one"], DOC_TASK)
    assert inner.calls == 1 and b == [a[1], a[0]]
    emb.embed(["one"], QUERY_TASK)  # different task -> different key
    assert inner.calls == 2
    assert emb.cache.hits >= 2


def test_cache_survives_new_process(tmp_path):
    CachedEmbedder(FakeEmbedder(), DiskCache(tmp_path, "emb")).embed(["persist me"], DOC_TASK)
    fresh_inner = FakeEmbedder()
    CachedEmbedder(fresh_inner, DiskCache(tmp_path, "emb")).embed(["persist me"], DOC_TASK)
    assert fresh_inner.calls == 0


def test_disk_cache_corrupt_file_is_a_miss(tmp_path):
    cache = DiskCache(tmp_path, "x")
    key = content_hash("k")
    cache.set(key, [1, 2])
    assert cache.get(key) == [1, 2]
    cache._path(key).write_text("{not json", encoding="utf-8")
    assert cache.get(key) is None


def test_content_hash_is_separator_safe():
    assert content_hash("ab", "c") != content_hash("a", "bc")
    assert content_hash("x") == content_hash("x")


def test_embeddings_can_be_switched_off(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", SECRET)
    monkeypatch.setenv("FAIRCLICK_EMBEDDINGS", "off")
    emb, reason = default_embedder()
    assert emb is None and "turned off" in reason
