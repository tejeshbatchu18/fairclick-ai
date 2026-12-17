"""Pipeline: one batched call per page, prompt contents, fallbacks, caching, determinism."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from rag.cache import DiskCache
from rag.kb_build import build_kb
from rag.llm import CachedLLM, GeminiLLM, LLMError, default_llm
from rag.pipeline import analyze
from rag.prompts import RESPONSE_SCHEMA, SYSTEM, extract_payload
from rag.retriever import Retriever
from tests.conftest import FIXTURES
from tests.fakes import FakeLLM
from scanner.ingest import ingest_files

SECRET = "AIza-TEST-SECRET-456"


def test_one_llm_call_per_page_with_candidates(journey):
    llm = FakeLLM()
    r = analyze(journey, Retriever(build_kb()), llm)
    pages_with_candidates = {c.page_id for c in r.candidates}
    assert llm.calls == r.llm_batches == len(pages_with_candidates) == 3


def test_no_candidates_no_llm_call():
    clean = ingest_files(sorted((FIXTURES / "clean").glob("*.html")))
    llm = FakeLLM()
    r = analyze(clean, Retriever(build_kb()), llm)
    assert llm.calls == 0 and r.findings == [] and r.mode == "llm"


def test_prompt_contains_only_candidates_and_their_chunks(journey):
    llm = FakeLLM()
    r = analyze(journey, Retriever(build_kb()), llm)
    bundles = {b.candidate_id: b for b in r.bundles}
    for prompt in llm.prompts:
        payload = extract_payload(prompt)
        assert set(payload) == {"page_id", "allowed_labels", "candidates"}
        for c in payload["candidates"]:
            b = bundles[c["candidate_id"]]
            sent = {x["id"] for x in c["retrieved"]["guidelines"] + c["retrieved"]["examples"] + c["retrieved"]["page"]}
            sent.add(c["retrieved"]["playbook"]["id"])
            assert sent == set(b.chunk_ids())
            assert not any(x["placeholder"] for x in c["retrieved"]["guidelines"])
    assert "none" in llm.systems[0] and "possible" in llm.systems[0] and "needs review" in llm.systems[0]
    page_html_bits = ["<script", "<div", "Secret upsell"]
    assert not any(bit in p for p in llm.prompts for bit in page_html_bits)


def test_llm_failure_gives_unexplained_rule_findings(journey):
    r = analyze(journey, Retriever(build_kb()), FakeLLM(fail=True))
    assert r.mode == "rules_only" and r.findings == [] and len(r.unexplained) == 11
    for f in r.unexplained:
        assert f.status == "unexplained" and f.confidence is None
        assert "possible" in f.explanation.lower() and "needs review" in f.explanation.lower()
        assert journey.page(f.page_id).contains_text(f.page_quote)
    assert any("unexplained" in w for w in r.warnings)


def test_no_llm_at_all(journey):
    r = analyze(journey, Retriever(build_kb()), None, llm_unavailable_reason="GEMINI_API_KEY is not set")
    assert r.mode == "rules_only" and len(r.unexplained) == 11 and r.llm_batches == 0
    assert "GEMINI_API_KEY is not set" in r.warnings


def test_bad_answer_shape_falls_back(journey):
    r = analyze(journey, Retriever(build_kb()), FakeLLM(bad_shape=True))
    assert len(r.unexplained) == 11 and r.mode == "rules_only"


def test_skipped_candidate_is_unexplained(journey):
    r = analyze(journey, Retriever(build_kb()), FakeLLM(edit={"nagging": None, "fake_scarcity": lambda i: None}))
    assert [f.detector for f in r.unexplained] == ["fake_scarcity"]
    assert len(r.findings) == 10


def test_unknown_or_duplicate_ids_rejected(journey):
    extra = [{"candidate_id": "made_up:1", "pattern": "nagging", "confidence": 0.9, "explanation": "x",
              "guideline_chunk_ids": [], "page_quote": "x", "user_advice": "x"}]
    r = analyze(journey, Retriever(build_kb()), FakeLLM(extra_items=extra))
    assert sum(1 for x in r.rejected if x.candidate_id == "made_up:1") == 3  # once per page batch
    assert len(r.findings) == 11


def test_results_are_deterministic(journey):
    a = analyze(journey, Retriever(build_kb()), FakeLLM()).to_dict()
    b = analyze(journey, Retriever(build_kb()), FakeLLM()).to_dict()
    a.pop("seconds"), b.pop("seconds")
    assert a == b
    assert "Not legal advice" in a["note"]


# ---------------------------------------------------------------- Gemini client wrapper
class FakeGenClient:
    def __init__(self, texts=None, errors=None):
        self.texts = list(texts or [])
        self.errors = list(errors or [])
        self.requests = []
        self.models = self

    def generate_content(self, model, contents, config):
        self.requests.append({"model": model, "config": config})
        if self.errors:
            raise self.errors.pop(0)
        return SimpleNamespace(text=self.texts.pop(0))


class ApiError(Exception):
    def __init__(self, code):
        super().__init__(f"api error {code}")
        self.code = code


def test_gemini_json_config_and_parse():
    client = FakeGenClient(texts=['{"findings": []}'])
    llm = GeminiLLM(client=client, model="test-model", fallbacks=[])
    assert llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA) == {"findings": []}
    cfg = client.requests[0]["config"]
    assert getattr(cfg, "response_mime_type") == "application/json"
    assert getattr(cfg, "response_json_schema") == RESPONSE_SCHEMA
    assert getattr(cfg, "temperature") == 0.0 and client.requests[0]["model"] == "test-model"


def test_gemini_retries_429_and_bad_json_then_succeeds():
    slept = []
    client = FakeGenClient(texts=["not json", '{"findings": []}'], errors=[ApiError(429)])
    llm = GeminiLLM(client=client, sleep=slept.append, base_delay=1, fallbacks=[])
    assert llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA) == {"findings": []}
    assert slept == [5, 2] and llm.calls == 3  # 429 waits 5x longer


def test_gemini_does_not_retry_404_and_hints_model(monkeypatch, caplog):
    monkeypatch.setenv("GEMINI_API_KEY", SECRET)
    client = FakeGenClient(errors=[ApiError(404)])
    llm = GeminiLLM(client=client, sleep=lambda s: None, fallbacks=[])
    with pytest.raises(LLMError, match="FAIRCLICK_LLM_MODEL") as err:
        llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA)
    assert llm.calls == 1 and SECRET not in str(err.value) and SECRET not in caplog.text


def test_gemini_gives_up_after_retries():
    client = FakeGenClient(errors=[ApiError(503)] * 4)
    llm = GeminiLLM(client=client, sleep=lambda s: None, max_retries=3, fallbacks=[])
    with pytest.raises(LLMError, match="503"):
        llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA)


def test_missing_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr("rag.llm.load_env_file", lambda: None)
    llm, reason = default_llm()
    assert llm is None and "unexplained" in reason


def test_cached_llm_sends_same_prompt_once(tmp_path, journey):
    inner = FakeLLM()
    cached = CachedLLM(inner, DiskCache(tmp_path, "llm"))
    r1 = analyze(journey, Retriever(build_kb()), cached)
    r2 = analyze(journey, Retriever(build_kb()), CachedLLM(inner, DiskCache(tmp_path, "llm")))
    assert inner.calls == 3
    assert r1.llm_api_calls == 3 and r2.llm_api_calls == 0 and r2.llm_cache_hits == 3
    assert [f.to_dict() for f in r1.findings] == [f.to_dict() for f in r2.findings]


class ModelClient:
    """Fake client whose answer depends on the model name."""

    def __init__(self, behaviour):
        self.behaviour = behaviour  # model -> exception or JSON text
        self.requests = []
        self.models = self

    def generate_content(self, model, contents, config):
        self.requests.append(model)
        b = self.behaviour[model]
        if isinstance(b, Exception):
            raise b
        return SimpleNamespace(text=b)


def test_overloaded_model_falls_back():
    client = ModelClient({"main": ApiError(503), "backup": '{"findings": []}'})
    slept = []
    llm = GeminiLLM(client=client, model="main", fallbacks=["backup"], sleep=slept.append, max_retries=3)
    assert llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA) == {"findings": []}
    assert client.requests == ["main"] * 4 + ["backup"] and llm.last_model == "backup"


def test_missing_model_falls_back_without_retry():
    client = ModelClient({"gone": ApiError(404), "backup": '{"findings": []}'})
    llm = GeminiLLM(client=client, model="gone", fallbacks=["backup"], sleep=lambda s: None)
    llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA)
    assert client.requests == ["gone", "backup"]


def test_auth_error_does_not_fall_back():
    client = ModelClient({"main": ApiError(403), "backup": '{"findings": []}'})
    llm = GeminiLLM(client=client, model="main", fallbacks=["backup"], sleep=lambda s: None)
    with pytest.raises(LLMError, match="403"):
        llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA)
    assert client.requests == ["main"]


def test_all_models_down_lists_each(monkeypatch):
    client = ModelClient({"a": ApiError(503), "b": ApiError(503)})
    llm = GeminiLLM(client=client, model="a", fallbacks=["b"], sleep=lambda s: None, max_retries=1)
    with pytest.raises(LLMError) as err:
        llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA)
    assert "a: " in str(err.value) and "b: " in str(err.value) and "check_gemini" in str(err.value)


def test_rate_limit_waits_as_long_as_google_asks():
    class Err429(Exception):
        code = 429
        message = "Quota exceeded. Please retry in 23.4s."
    client = ModelClient({"main": Err429(), "backup": '{"findings": []}'})
    slept = []
    llm = GeminiLLM(client=client, model="main", fallbacks=["backup"], sleep=slept.append, max_retries=1)
    llm.generate_json(SYSTEM, "p", RESPONSE_SCHEMA)
    assert slept == [pytest.approx(24.4)]


def test_default_fallbacks_from_env(monkeypatch):
    monkeypatch.setenv("FAIRCLICK_LLM_FALLBACKS", "x-flash, y-flash")
    llm = GeminiLLM(client=ModelClient({}), model="main")
    assert llm.models == ["main", "x-flash", "y-flash"]
    monkeypatch.setenv("FAIRCLICK_LLM_FALLBACKS", "")
    assert GeminiLLM(client=ModelClient({}), model="main").models == ["main"]


def test_unavailable_model_is_skipped_for_rest_of_run(caplog):
    client = ModelClient({"main": ApiError(503), "backup": '{"findings": []}'})
    llm = GeminiLLM(client=client, model="main", fallbacks=["backup"], sleep=lambda s: None, max_retries=2)
    llm.generate_json(SYSTEM, "p1", RESPONSE_SCHEMA)
    llm.generate_json(SYSTEM, "p2", RESPONSE_SCHEMA)
    assert client.requests == ["main"] * 3 + ["backup", "backup"]  # main not retried on the 2nd page
    assert "main" in llm.skipped and "Skipping model main" in caplog.text


def test_all_skipped_fails_fast_without_calls():
    client = ModelClient({"a": ApiError(404), "b": ApiError(404)})
    llm = GeminiLLM(client=client, model="a", fallbacks=["b"], sleep=lambda s: None)
    with pytest.raises(LLMError):
        llm.generate_json(SYSTEM, "p1", RESPONSE_SCHEMA)
    n = len(client.requests)
    with pytest.raises(LLMError, match="skipped"):
        llm.generate_json(SYSTEM, "p2", RESPONSE_SCHEMA)
    assert len(client.requests) == n
