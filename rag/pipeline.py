"""Stage 4 pipeline: detectors -> retrieval -> one LLM call per page -> verifier.

If the LLM is unavailable or fails for a page, that page's candidates are
returned as rule findings marked "unexplained" (nothing is silently dropped).
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Sequence

from detectors import run_detectors
from detectors._registry import Candidate
from rag.llm import LLM, LLMError
from rag.prompts import build_prompt, schema_for, system_for
from rag.retriever import RetrievalBundle, Retriever
from rag.verifier import LOW_CONFIDENCE_THRESHOLD, Finding, Rejection, Verifier, unexplained_finding
from scanner.chunker import build_journey_chunks
from scanner.models import Journey

log = logging.getLogger(__name__)


@dataclass
class AnalysisResult:
    """Everything Stage 5 (scoring) and Stage 6 (API/UI) need."""

    findings: list[Finding]
    """Verified findings: the only ones that count towards the score."""
    low_confidence: list[Finding]
    unexplained: list[Finding]
    rejected: list[Rejection]
    dismissed: list[str]
    """candidate ids the model answered 'none' for."""
    candidates: list[Candidate]
    bundles: list[RetrievalBundle]
    llm_batches: int = 0
    llm_api_calls: int = 0
    llm_cache_hits: int = 0
    mode: str = "rules_only"
    """llm | partial | rules_only"""
    retrieval_mode: str = "bm25"
    kb_pending: bool = True
    warnings: list[str] = field(default_factory=list)
    seconds: float = 0.0

    @property
    def rejected_count(self) -> int:
        return len(self.rejected)

    def to_dict(self) -> dict:
        return {
            "findings": [f.to_dict() for f in self.findings],
            "low_confidence": [f.to_dict() for f in self.low_confidence],
            "unexplained": [f.to_dict() for f in self.unexplained],
            "rejected": [r.to_dict() for r in self.rejected],
            "rejected_count": self.rejected_count,
            "dismissed": list(self.dismissed),
            "llm_batches": self.llm_batches, "llm_api_calls": self.llm_api_calls,
            "llm_cache_hits": self.llm_cache_hits, "mode": self.mode,
            "retrieval_mode": self.retrieval_mode, "kb_pending": self.kb_pending,
            "warnings": list(self.warnings), "seconds": round(self.seconds, 3),
            "note": "Possible dark patterns that need review. Not legal advice.",
        }


def append_rejected_log(rejected: Sequence[Rejection], path: Path) -> None:
    """Append rejections as JSON lines (the rejected-findings log)."""
    if not rejected:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for r in rejected:
            fh.write(json.dumps(r.to_dict(), ensure_ascii=False) + "\n")


def analyze(journey: Journey, retriever: Retriever, llm: Optional[LLM] = None,
            candidates: Optional[list[Candidate]] = None, threshold: float = LOW_CONFIDENCE_THRESHOLD,
            rejected_log: Optional[Path] = None, llm_unavailable_reason: Optional[str] = None,
            language: str = "en") -> AnalysisResult:
    """Run the full Stage 1-4 analysis for one journey."""
    t0 = time.perf_counter()
    if candidates is None:
        run = run_detectors(journey)
        candidates = run.candidates
        warnings = [f"detector {i.detector} issue on {i.page_id}: {i.message}" for i in run.issues]
    else:
        warnings = []
    bundles = retriever.retrieve(candidates, journey, build_journey_chunks(journey))
    by_id = {b.candidate_id: b for b in bundles}
    verifier = Verifier(retriever.kb, threshold)
    result = AnalysisResult([], [], [], [], [], list(candidates), bundles,
                            retrieval_mode=retriever.mode, kb_pending=retriever.kb.status.pending)
    if llm is None and llm_unavailable_reason:
        warnings.append(llm_unavailable_reason)

    explained_pages, failed_pages = 0, 0
    for page in journey.pages:
        page_cands = [c for c in candidates if c.page_id == page.page_id]
        if not page_cands:
            continue
        raw_items: Optional[list] = None
        if llm is not None:
            prompt = build_prompt(page.page_id, page_cands, [by_id[c.candidate_id] for c in page_cands],
                                  retriever.kb)
            result.llm_batches += 1
            try:
                data = llm.generate_json(system_for(language), prompt, schema_for(language))
                items = data.get("findings")
                if not isinstance(items, list):
                    raise LLMError("LLM answer has no 'findings' list; findings are marked unexplained.")
                raw_items = items
                explained_pages += 1
            except LLMError as exc:
                failed_pages += 1
                warnings.append(f"{page.page_id}: {exc}")

        answered: dict[str, object] = {}
        if raw_items is not None:
            for item in raw_items:
                cid = item.get("candidate_id") if isinstance(item, dict) else None
                if cid not in {c.candidate_id for c in page_cands}:
                    result.rejected.append(Rejection(str(cid), "SCHEMA", "unknown candidate_id for this page",
                                                     item if isinstance(item, dict) else {"value": repr(item)[:200]}))
                    continue
                if cid in answered:
                    result.rejected.append(Rejection(cid, "SCHEMA", "duplicate answer for candidate", item))
                    continue
                answered[cid] = item

        for c in page_cands:
            b = by_id[c.candidate_id]
            if c.candidate_id not in answered:
                result.unexplained.append(unexplained_finding(c, b, retriever.kb, page))
                continue
            outcome = verifier.check(answered[c.candidate_id], c, b, page, language)
            if outcome is None:
                result.dismissed.append(c.candidate_id)
            elif isinstance(outcome, Rejection):
                result.rejected.append(outcome)
            elif outcome.status == "verified":
                result.findings.append(outcome)
            else:
                result.low_confidence.append(outcome)

    for r in result.rejected:
        log.info("verifier rejected %s (%s): %s", r.candidate_id, r.rule, r.reason)
    if rejected_log is not None:
        append_rejected_log(result.rejected, rejected_log)

    if llm is not None:
        result.llm_api_calls = getattr(llm, "api_calls", result.llm_batches)
        result.llm_cache_hits = getattr(llm, "cache_hits", 0)
    if llm is None:
        result.mode = "rules_only"
    elif failed_pages == 0:
        result.mode = "llm"
    else:
        result.mode = "partial" if explained_pages else "rules_only"
    result.warnings = list(dict.fromkeys(retriever.warnings + warnings))
    result.seconds = time.perf_counter() - t0
    return result
