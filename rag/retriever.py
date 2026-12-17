"""Hybrid retrieval: BM25 + embeddings merged by reciprocal rank fusion (RRF).

For each detector candidate it returns:
  - top 3 guideline chunks (KB1),
  - top 2 labelled examples (KB1, pattern or "clean"),
  - top 3 page chunks (KB2, built per scan; the candidate's own element first),
  - the playbook entry for the candidate's detector (looked up, not searched).

Query = element text + nearby text + signal (+ the detector's working title).
If embeddings are unavailable or fail, retrieval runs on BM25 alone and
says so in `mode` and `warnings`.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Iterable, Optional, Sequence

import numpy as np
from rank_bm25 import BM25Okapi

from detectors._labels import WORKING_LABELS
from detectors._registry import Candidate
from rag.embeddings import DOC_TASK, QUERY_TASK, Embedder, EmbeddingError
from rag.kb_build import KnowledgeBase
from scanner.chunker import build_journey_chunks
from scanner.models import Chunk, Journey

log = logging.getLogger(__name__)

RRF_K = 60
TOP_GUIDELINES = 3
TOP_EXAMPLES = 2
TOP_PAGE = 3
MAX_PAGE_EMBED = int(__import__("os").environ.get("FAIRCLICK_MAX_PAGE_EMBED", "120"))
"""Real pages can have thousands of chunks; embedding them all on the free tier means many rate-limited calls.
Above this many page chunks, the per-scan page index uses keyword search only (KB1 stays hybrid)."""
_POOL = 20
"""How deep each ranked list goes before fusion."""

_TOKEN_RE = re.compile(r"[a-z0-9₹$€£]+")
_STOP = {
    "a", "an", "the", "and", "or", "of", "to", "in", "on", "for", "with", "is", "are", "be", "by", "at",
    "this", "that", "it", "as", "from", "your", "you", "our", "we", "any", "all", "not", "no", "if",
}


def tokenize(text: str) -> list[str]:
    """Lowercase word tokens, stop words removed, light suffix stemming. Deterministic."""
    out = []
    for t in _TOKEN_RE.findall(text.lower()):
        if t in _STOP or len(t) < 2:
            continue
        for suf in ("ing", "ed", "s"):
            if t.endswith(suf) and len(t) - len(suf) >= 3 and not t.endswith("ss"):
                t = t[: -len(suf)]
                break
        out.append(t)
    return out


def rrf(rankings: Sequence[Sequence[int]], k: int = RRF_K) -> dict[int, float]:
    """Reciprocal rank fusion: score(d) = sum over lists of 1 / (k + rank), rank from 1."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, doc in enumerate(ranking, start=1):
            scores[doc] = scores.get(doc, 0.0) + 1.0 / (k + rank)
    return scores


class VectorIndex:
    """Inner-product search over unit vectors. FAISS when installed, NumPy otherwise."""

    def __init__(self, vectors: list[list[float]]) -> None:
        self.matrix = np.asarray(vectors, dtype="float32")
        self.backend = "numpy"
        self._faiss = None
        try:
            import faiss  # type: ignore

            index = faiss.IndexFlatIP(self.matrix.shape[1])
            index.add(self.matrix)
            self._faiss = index
            self.backend = "faiss"
        except Exception:  # noqa: BLE001 - optional dependency
            pass

    def search(self, query: list[float], k: int) -> list[int]:
        q = np.asarray([query], dtype="float32")
        k = min(k, len(self.matrix))
        if k <= 0:
            return []
        if self._faiss is not None:
            scores, idx = self._faiss.search(q, k)
            pairs = [(float(s), int(i)) for s, i in zip(scores[0], idx[0]) if i >= 0]
        else:
            sims = self.matrix @ q[0]
            pairs = [(float(sims[i]), int(i)) for i in range(len(sims))]
        pairs.sort(key=lambda p: (-round(p[0], 6), p[1]))  # ties -> original order (deterministic)
        return [i for _, i in pairs[:k]]


@dataclass
class Hit:
    """A retrieved chunk with its fused score and per-list ranks (for transparency)."""

    chunk: Chunk
    score: float
    ranks: dict[str, int]

    def to_dict(self) -> dict:
        return {"id": self.chunk.id, "kind": self.chunk.kind, "pattern": self.chunk.pattern,
                "score": round(self.score, 6), "ranks": dict(self.ranks), "source": self.chunk.source,
                "reference": self.chunk.reference, "text": self.chunk.text}


class HybridIndex:
    """BM25 + optional dense vectors over one list of chunks."""

    def __init__(self, chunks: Sequence[Chunk], embedder: Optional[Embedder] = None, name: str = "index") -> None:
        self.chunks = list(chunks)
        self.name = name
        self.warnings: list[str] = []
        self._bm25 = BM25Okapi([tokenize(c.text) or ["_"] for c in self.chunks]) if self.chunks else None
        self.vectors: Optional[VectorIndex] = None
        self.embedder = embedder
        if embedder is not None and self.chunks:
            try:
                self.vectors = VectorIndex(embedder.embed([c.text for c in self.chunks], DOC_TASK))
            except EmbeddingError as exc:
                self.warnings.append(str(exc))
                self.embedder = None

    @property
    def mode(self) -> str:
        return "hybrid" if self.vectors is not None else "bm25"

    def bm25_ranking(self, query: str, n: int = _POOL) -> list[int]:
        if not self._bm25:
            return []
        scores = self._bm25.get_scores(tokenize(query) or ["_"])
        order = sorted(range(len(scores)), key=lambda i: (-round(float(scores[i]), 9), i))
        return [i for i in order[:n] if scores[i] > 0]

    def search(self, query: str, k: int, query_vector: Optional[list[float]] = None,
               prior: Iterable[int] = (), exclude: Iterable[int] = ()) -> list[Hit]:
        """Fuse BM25, vector and optional prior rankings; return top k hits."""
        skip = set(exclude)
        lists: dict[str, list[int]] = {"bm25": [i for i in self.bm25_ranking(query) if i not in skip]}
        if self.vectors is not None and query_vector is not None:
            lists["vector"] = [i for i in self.vectors.search(query_vector, _POOL + len(skip)) if i not in skip]
        prior = [i for i in prior if i not in skip]
        if prior:
            lists["pattern_prior"] = prior
        fused = rrf(list(lists.values()))
        order = sorted(fused, key=lambda i: (-round(fused[i], 9), i))[:k]
        return [Hit(self.chunks[i], fused[i],
                    {name: lst.index(i) + 1 for name, lst in lists.items() if i in lst}) for i in order]


@dataclass
class RetrievalBundle:
    """Everything retrieved for one candidate; the only context Stage 4 may use."""

    candidate_id: str
    query: str
    guidelines: list[Hit]
    examples: list[Hit]
    page: list[Hit]
    playbook: Optional[Chunk]
    mode: str

    def chunk_ids(self) -> list[str]:
        """Every chunk id the LLM may cite for this candidate."""
        ids = [h.chunk.id for h in self.guidelines + self.examples + self.page]
        return ids + ([self.playbook.id] if self.playbook else [])

    def to_dict(self) -> dict:
        return {"candidate_id": self.candidate_id, "query": self.query, "mode": self.mode,
                "guidelines": [h.to_dict() for h in self.guidelines],
                "examples": [h.to_dict() for h in self.examples],
                "page": [h.to_dict() for h in self.page],
                "playbook": self.playbook.to_dict() if self.playbook else None}


def covers(chunk: Chunk, label: str) -> bool:
    """True if a guideline chunk is mapped to this FairClick label (one section can cover several)."""
    return chunk.pattern == label or label in chunk.meta.get("labels", [])


def build_query(c: Candidate) -> str:
    """Element text + nearby text + signal words + the detector's working title."""
    title = WORKING_LABELS.get(c.detector, {}).get("title", "")
    return " ".join(x for x in (c.text, c.context, c.signal.replace("_", " "), title) if x)


@dataclass
class Retriever:
    """KB1 indexes built once; KB2 (page) index built per scan."""

    kb: KnowledgeBase
    embedder: Optional[Embedder] = None
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.guideline_index = HybridIndex(self.kb.guidelines, self.embedder, "guidelines")
        self.example_index = HybridIndex(self.kb.examples, self.guideline_index.embedder, "examples")
        if self.guideline_index.embedder is None:
            self.embedder = None
        self.warnings.extend(self.guideline_index.warnings + self.example_index.warnings)
        if self.kb.status.pending:
            self.warnings.append(self.kb.status.message)

    @property
    def mode(self) -> str:
        return "hybrid" if self.embedder is not None else "bm25"

    def _embed_queries(self, queries: list[str]) -> list[Optional[list[float]]]:
        if self.embedder is None or not queries:
            return [None] * len(queries)
        try:
            return list(self.embedder.embed(queries, QUERY_TASK))
        except EmbeddingError as exc:
            self.warnings.append(str(exc))
            self.embedder = None
            return [None] * len(queries)

    def retrieve(self, candidates: Sequence[Candidate], journey: Journey,
                 page_chunks: Optional[list[Chunk]] = None) -> list[RetrievalBundle]:
        """One bundle per candidate, in candidate order. Deterministic for the same inputs."""
        chunks = page_chunks if page_chunks is not None else build_journey_chunks(journey)
        page_embedder = self.embedder if len(chunks) <= MAX_PAGE_EMBED else None
        page_index = HybridIndex(chunks, page_embedder, "page")
        if page_index.warnings:
            self.warnings.extend(page_index.warnings)
            self.embedder = None
        queries = [build_query(c) for c in candidates]
        qvecs = self._embed_queries(queries)
        mode = self.mode if page_index.vectors is not None or not chunks or page_embedder is None else "bm25"

        bundles = []
        for c, q, qv in zip(candidates, queries, qvecs):
            prior = [i for i, ch in enumerate(self.kb.guidelines) if covers(ch, c.detector)]
            guide = self.guideline_index.search(q, TOP_GUIDELINES, qv, prior=prior)
            ex = self.example_index.search(q, TOP_EXAMPLES, qv)
            own = self._own_chunk(c, chunks)
            rest = page_index.search(q, TOP_PAGE - (1 if own is not None else 0), qv,
                                     exclude=[own] if own is not None else [])
            page_hits = ([Hit(chunks[own], 1.0, {"own_element": 1})] if own is not None else []) + rest
            bundles.append(RetrievalBundle(c.candidate_id, q, guide, ex, page_hits,
                                           self.kb.playbook_for(c.detector), mode))
        return bundles

    @staticmethod
    def _own_chunk(c: Candidate, chunks: list[Chunk]) -> Optional[int]:
        """Index of the chunk for the candidate's element (or the chunk it was merged into)."""
        for i, ch in enumerate(chunks):
            if ch.element_id == c.element_id:
                return i
        for i, ch in enumerate(chunks):
            if ch.page_id == c.page_id and c.text and ch.text == c.text:
                return i
        return None
