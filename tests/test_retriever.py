"""Hybrid retrieval: RRF, BM25, vectors, fallbacks, per-candidate bundles."""
from __future__ import annotations

import pytest

from detectors import run_detectors
from rag.kb_build import build_kb
from rag.retriever import (TOP_EXAMPLES, TOP_GUIDELINES, TOP_PAGE, HybridIndex, Retriever, VectorIndex,
                           build_query, covers, rrf, tokenize)
from scanner.models import Chunk
from tests.fakes import FakeEmbedder


def _chunks(*texts):
    return [Chunk(id=f"c{i}", kind="guideline", text=t, source="s", reference="r") for i, t in enumerate(texts)]


def test_tokenize():
    assert tokenize("The Offers are ENDING in 02:14!") == ["offer", "end", "02", "14"]
    assert tokenize("a an the") == []
    assert tokenize("prices price renewed renew address") == ["price", "price", "renew", "renew", "address"]


def test_rrf_math():
    s = rrf([[1, 2, 3], [2, 1]], k=60)
    assert s[1] == pytest.approx(1 / 61 + 1 / 62)
    assert s[2] == pytest.approx(1 / 62 + 1 / 61)
    assert s[3] == pytest.approx(1 / 63)


def test_bm25_ranks_matching_text_first():
    idx = HybridIndex(_chunks("cookie banner consent", "countdown timer urgency", "gift wrap price"))
    assert idx.mode == "bm25"
    hits = idx.search("timer counting down urgency", 2)
    assert hits[0].chunk.id == "c1" and "bm25" in hits[0].ranks


def test_no_match_returns_nothing_rather_than_filler():
    idx = HybridIndex(_chunks("cookie banner", "gift wrap"))
    assert idx.search("zebra", 3) == []


def test_hybrid_uses_vectors():
    idx = HybridIndex(_chunks("cookie banner consent", "countdown timer urgency", "gift wrap price"), FakeEmbedder())
    assert idx.mode == "hybrid"
    q = FakeEmbedder().embed(["countdown timer"], "q")[0]
    hits = idx.search("countdown timer", 3, q)
    assert hits[0].chunk.id == "c1"
    assert set(hits[0].ranks) == {"bm25", "vector"}
    assert len(hits) == 3  # vector list fills the remaining slots


def test_prior_list_boosts_pattern_chunk():
    idx = HybridIndex(_chunks("urgency timer text", "urgency timer text again", "unrelated"))
    hits = idx.search("urgency timer", 3, prior=[1])
    assert hits[0].chunk.id == "c1" and hits[0].ranks["pattern_prior"] == 1


def test_embedder_failure_at_build_falls_back_to_bm25():
    idx = HybridIndex(_chunks("a b c", "d e f"), FakeEmbedder(fail=True))
    assert idx.mode == "bm25" and "BM25" in idx.warnings[0]


def test_faiss_and_numpy_agree():
    emb = FakeEmbedder()
    vecs = emb.embed(["cookie consent", "countdown timer", "gift wrap", "timer reset"], "d")
    q = emb.embed(["timer"], "q")[0]
    a = VectorIndex(vecs)
    b = VectorIndex(vecs)
    b._faiss, b.backend = None, "numpy"
    assert a.search(q, 4) == b.search(q, 4)


@pytest.fixture()
def scan(journey):
    return journey, run_detectors(journey).candidates


def _check_bundles(bundles, journey, kb, full: bool):
    for b in bundles:
        assert len(b.guidelines) <= TOP_GUIDELINES and len(b.examples) <= TOP_EXAMPLES and len(b.page) <= TOP_PAGE
        if full:
            assert (len(b.guidelines), len(b.examples), len(b.page)) == (TOP_GUIDELINES, TOP_EXAMPLES, TOP_PAGE)
        assert all(h.chunk.kind == "guideline" for h in b.guidelines)
        assert all(h.chunk.kind == "example" for h in b.examples)
        assert all(h.chunk.kind == "page" and journey.page(h.chunk.page_id) for h in b.page)
        assert b.playbook is not None and b.playbook.id in b.chunk_ids()


def test_bm25_retrieval_on_fixtures(scan):
    journey, cands = scan
    kb = build_kb()
    r = Retriever(kb)
    assert r.mode == "bm25"
    assert not any("not loaded" in w for w in r.warnings)  # official text is loaded
    bundles = r.retrieve(cands, journey)
    assert [b.candidate_id for b in bundles] == [c.candidate_id for c in cands]
    _check_bundles(bundles, journey, kb, full=False)
    for c, b in zip(cands, bundles):
        assert covers(b.guidelines[0].chunk, c.detector)  # the official section for this pattern ranks first
        assert b.page[0].chunk.element_id == c.element_id or b.page[0].chunk.text == c.text
        assert b.page[0].ranks == {"own_element": 1}
        assert b.mode == "bm25"


def test_hybrid_retrieval_fills_every_slot(scan, tmp_path):
    journey, cands = scan
    kb = build_kb()
    r = Retriever(kb, FakeEmbedder())
    bundles = r.retrieve(cands, journey)
    assert r.mode == "hybrid" and all(b.mode == "hybrid" for b in bundles)
    _check_bundles(bundles, journey, kb, full=True)


def test_query_embedding_failure_falls_back(scan):
    journey, cands = scan
    emb = FakeEmbedder()
    r = Retriever(build_kb(), emb)
    emb.fail = True  # KB indexed fine; fails on the per-scan page index / queries
    bundles = r.retrieve(cands, journey)
    assert r.mode == "bm25" and all(b.mode == "bm25" for b in bundles)
    assert any("BM25" in w for w in r.warnings)


def test_retrieval_is_deterministic(scan):
    journey, cands = scan
    a = [b.to_dict() for b in Retriever(build_kb(), FakeEmbedder()).retrieve(cands, journey)]
    b = [b.to_dict() for b in Retriever(build_kb(), FakeEmbedder()).retrieve(cands, journey)]
    assert a == b


def test_query_contains_text_context_and_signal(scan):
    _, cands = scan
    c = next(x for x in cands if x.detector == "drip_pricing" and x.signal == "fee_first_shown_late")
    q = build_query(c)
    assert c.text in q and "fee first shown late" in q and "Drip pricing" in q
    assert c.context[:20] in q


def test_no_candidates_no_calls(journey):
    emb = FakeEmbedder()
    r = Retriever(build_kb(), emb)
    calls = emb.calls
    assert r.retrieve([], journey) == []
    assert emb.calls == calls + 1  # page index only; no query embedding call


def test_large_real_page_skips_page_embeddings(scan, monkeypatch):
    journey, cands = scan
    import rag.retriever as R
    monkeypatch.setattr(R, "MAX_PAGE_EMBED", 5)  # fixture pages have more chunks than this
    emb = FakeEmbedder()
    r = Retriever(build_kb(), emb)
    before = emb.texts_embedded
    bundles = r.retrieve(cands, journey)
    page_texts = sum(len(b.page) for b in bundles)
    assert page_texts and emb.texts_embedded - before == len(cands)  # only the queries, no page chunks
    assert all(len(b.page) >= 1 for b in bundles)
