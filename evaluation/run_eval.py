"""Compare three systems on the mock shop.

S1  rules only (detector candidates)
S2  LLM only: page text -> LLM, no retrieval, no verifier
S3  full FairClick: rules + retrieval + LLM + verifier (verified findings)

    python evaluation/run_eval.py            # S1 always; S2/S3 only if GEMINI_API_KEY is set
    python evaluation/run_eval.py --skip-llm

Writes evaluation/results.json and prints a table. Only numbers this script
actually produced are written. The test set is small and self-made by the
same author as the detectors; results do not describe real websites.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from bs4 import Tag  # noqa: E402

from detectors import run_detectors  # noqa: E402
from detectors._labels import WORKING_LABELS  # noqa: E402
from rag.kb_build import build_kb  # noqa: E402
from rag.pipeline import analyze  # noqa: E402
from rag.retriever import Retriever  # noqa: E402
from scanner.chunker import build_journey_chunks  # noqa: E402
from scanner.ingest import ingest_files  # noqa: E402
from scanner.models import Journey, normalize_text  # noqa: E402

SHOP = ROOT / "mockshop"
OUT = ROOT / "evaluation" / "results.json"

S2_SYSTEM = """You review shopping pages for POSSIBLE dark patterns.
Use the labels in allowed_labels. For each possible dark pattern on the page, give: pattern, page_quote (exact
words from the page), guideline_chunk_ids (ids from guideline_catalog that support it), confidence 0-1, and a
one-sentence explanation. Return JSON {"findings": [...]}. Return an empty list if you find none."""

S2_SCHEMA = {"type": "object", "properties": {"findings": {"type": "array", "items": {"type": "object", "properties": {
    "pattern": {"type": "string"}, "page_quote": {"type": "string"},
    "guideline_chunk_ids": {"type": "array", "items": {"type": "string"}},
    "confidence": {"type": "number"}, "explanation": {"type": "string"}},
    "required": ["pattern", "page_quote", "guideline_chunk_ids", "confidence", "explanation"]}}},
    "required": ["findings"]}


@dataclass
class Pred:
    journey: str
    page_id: str
    selector: Optional[str]
    pattern: str


def load_truth(shop: Path = SHOP) -> dict:
    return json.loads((shop / "ground_truth.json").read_text(encoding="utf-8"))


def load_journeys(truth: dict, shop: Path = SHOP) -> dict[str, Journey]:
    return {name: ingest_files([shop / f for f in files]) for name, files in truth["journeys"].items()}


# ------------------------------------------------------------------ matching
def _related(page, sel_a: Optional[str], sel_b: str) -> bool:
    """Same element, or one contains the other."""
    if not sel_a:
        return False
    try:
        a, b = page.soup.select_one(sel_a), page.soup.select_one(sel_b)
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(a, Tag) or not isinstance(b, Tag):
        return False
    return a is b or any(p is b for p in a.parents) or any(p is a for p in b.parents)


def score_predictions(preds: list[Pred], truth: dict, journeys: dict[str, Journey]) -> dict:
    gts = truth["patterns"]
    matched: set[int] = set()
    tp = fp = dup = 0
    per: dict[str, dict[str, int]] = {p: {"tp": 0, "fp": 0, "fn": 0} for p in WORKING_LABELS}
    clean_pages_hit: set[tuple[str, str]] = set()
    hard_hits = []
    for pr in preds:
        page = journeys[pr.journey].page(pr.page_id)
        if pr.journey in truth["clean_journeys"]:
            clean_pages_hit.add((pr.journey, pr.page_id))
        for hn in truth["hard_negatives"]:
            if hn["journey"] == pr.journey and hn["page"] == pr.page_id and page and _related(page, pr.selector, hn["selector"]):
                hard_hits.append({**hn, "predicted": pr.pattern})
        hit = None
        for i, g in enumerate(gts):
            if g["journey"] == pr.journey and g["page"] == pr.page_id and g["pattern"] == pr.pattern \
                    and page is not None and _related(page, pr.selector, g["selector"]):
                hit = i
                if i not in matched:
                    break
        if hit is None:
            fp += 1
            per.setdefault(pr.pattern, {"tp": 0, "fp": 0, "fn": 0})["fp"] += 1
        elif hit in matched:
            dup += 1
        else:
            matched.add(hit)
            tp += 1
            per[pr.pattern]["tp"] += 1
    for i, g in enumerate(gts):
        if i not in matched:
            per[g["pattern"]]["fn"] += 1

    def prf(t: int, f: int, n: int) -> dict:
        p = t / (t + f) if t + f else None
        r = t / (t + n) if t + n else None
        f1 = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
        return {"precision": _r(p), "recall": _r(r), "f1": _r(f1), "tp": t, "fp": f, "fn": n}

    clean_pages = sum(len(truth["journeys"][j]) for j in truth["clean_journeys"])
    return {
        **prf(tp, fp, len(gts) - len(matched)), "duplicates": dup, "ground_truth": len(gts),
        "per_pattern": {k: prf(v["tp"], v["fp"], v["fn"]) for k, v in per.items() if any(v.values())},
        "clean_pages": clean_pages, "clean_pages_flagged": len(clean_pages_hit),
        "clean_page_fp_rate": _r(len(clean_pages_hit) / clean_pages) if clean_pages else None,
        "hard_negatives": len(truth["hard_negatives"]), "hard_negatives_flagged": len(hard_hits),
        "hard_negative_hits": hard_hits,
    }


def _r(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(x, 3)


# ------------------------------------------------------------------ systems
def run_s1(journeys: dict[str, Journey]) -> tuple[list[Pred], dict]:
    t0 = time.perf_counter()
    preds = [Pred(n, c.page_id, c.selector, c.detector) for n, j in journeys.items() for c in run_detectors(j).candidates]
    return preds, {"seconds": round(time.perf_counter() - t0, 3), "llm_calls": 0}


def run_s2(journeys: dict[str, Journey], llm: Any, kb) -> tuple[list[Pred], dict]:
    """LLM only. Counts hallucinated citations (ids not in the KB) and quotes not on the page."""
    t0 = time.perf_counter()
    catalog = [{"id": c.id, "pattern": c.pattern} for c in kb.guidelines]
    kb_ids = {c["id"] for c in catalog}
    labels = list(WORKING_LABELS)
    preds, calls, cited, bad_cites, quotes, bad_quotes, failures = [], 0, 0, 0, 0, 0, 0
    for name, j in journeys.items():
        chunks = build_journey_chunks(j)
        for page in j.pages:
            texts = [c.text for c in chunks if c.page_id == page.page_id]
            prompt = json.dumps({"page_id": page.page_id, "allowed_labels": labels,
                                 "guideline_catalog": catalog, "page_text": texts}, ensure_ascii=False)
            calls += 1
            try:
                data = llm.generate_json(S2_SYSTEM, prompt, S2_SCHEMA)
            except Exception:  # noqa: BLE001
                failures += 1
                continue
            for f in data.get("findings", []) if isinstance(data, dict) else []:
                if not isinstance(f, dict):
                    continue
                ids = [str(x) for x in f.get("guideline_chunk_ids", []) or []]
                cited += len(ids)
                bad_cites += sum(1 for x in ids if x not in kb_ids)
                quote = normalize_text(str(f.get("page_quote", "")))
                quotes += 1
                on_page = bool(quote) and page.contains_text(quote)
                bad_quotes += 0 if on_page else 1
                el = next((c for c in chunks if c.page_id == page.page_id and quote and quote in c.text), None)
                preds.append(Pred(name, page.page_id, el.selector if el else None, str(f.get("pattern", ""))))
    return preds, {"seconds": round(time.perf_counter() - t0, 3), "llm_calls": calls, "llm_failures": failures,
                   "citations": cited, "hallucinated_citations": bad_cites,
                   "quotes": quotes, "quotes_not_on_page": bad_quotes}


def run_s3(journeys: dict[str, Journey], llm: Any, retriever: Retriever) -> tuple[list[Pred], dict]:
    t0 = time.perf_counter()
    preds, rejected, by_rule, calls, unexplained, low = [], 0, {}, 0, 0, 0
    for name, j in journeys.items():
        r = analyze(j, retriever, llm)
        calls += r.llm_batches
        unexplained += len(r.unexplained)
        low += len(r.low_confidence)
        rejected += r.rejected_count
        for x in r.rejected:
            by_rule[x.rule] = by_rule.get(x.rule, 0) + 1
        preds += [Pred(name, f.page_id, f.selector, f.pattern) for f in r.findings]
    return preds, {"seconds": round(time.perf_counter() - t0, 3), "llm_calls": calls,
                   "rejected_findings": rejected, "rejected_by_rule": by_rule,
                   "unexplained": unexplained, "low_confidence": low}


# ------------------------------------------------------------------ main
def evaluate(llm: Any = None, skip_reason: Optional[str] = None, shop: Path = SHOP,
             embedder: Any = None) -> dict:
    truth = load_truth(shop)
    journeys = load_journeys(truth, shop)
    kb = build_kb()
    results: dict[str, Any] = {
        "note": "Small, self-made test set (mockshop/). The same author wrote the detectors and the pages, so "
                "these numbers are optimistic. They do not describe real websites.",
        "test_set": {"journeys": len(truth["journeys"]), "pages": sum(len(v) for v in truth["journeys"].values()),
                     "injected_patterns": len(truth["patterns"]),
                     "pattern_types": len({p["pattern"] for p in truth["patterns"]}),
                     "hard_negatives": len(truth["hard_negatives"])},
        "kb_pending": kb.status.pending, "systems": {},
    }
    preds, meta = run_s1(journeys)
    results["systems"]["S1_rules_only"] = {**score_predictions(preds, truth, journeys), **meta}
    if llm is None:
        reason = skip_reason or "no LLM available"
        results["systems"]["S2_llm_only"] = {"skipped": reason}
        results["systems"]["S3_full"] = {"skipped": reason}
        return results
    preds, meta = run_s2(journeys, llm, kb)
    results["systems"]["S2_llm_only"] = {**score_predictions(preds, truth, journeys), **meta}
    retriever = Retriever(kb, embedder)
    preds, meta = run_s3(journeys, llm, retriever)
    results["systems"]["S3_full"] = {**score_predictions(preds, truth, journeys), **meta,
                                     "retrieval_mode": retriever.mode}
    return results


def table(results: dict) -> str:
    lines = [results["note"], "",
             f"{'system':<16}{'P':>7}{'R':>7}{'F1':>7}{'TP':>5}{'FP':>5}{'FN':>5}{'clean FP':>10}{'hard neg':>10}"
             f"{'LLM calls':>11}{'sec':>8}"]
    for name, r in results["systems"].items():
        if "skipped" in r:
            lines.append(f"{name:<16}skipped: {r['skipped']}")
            continue
        def s(x):
            return "-" if x is None else f"{x:.2f}"
        lines.append(f"{name:<16}{s(r['precision']):>7}{s(r['recall']):>7}{s(r['f1']):>7}{r['tp']:>5}{r['fp']:>5}"
                     f"{r['fn']:>5}{r['clean_pages_flagged']:>5}/{r['clean_pages']:<4}"
                     f"{r['hard_negatives_flagged']:>5}/{r['hard_negatives']:<4}{r['llm_calls']:>11}{r['seconds']:>8}")
    s2, s3 = results["systems"].get("S2_llm_only", {}), results["systems"].get("S3_full", {})
    if "skipped" not in s2 and "skipped" not in s3:
        lines.append("")
        lines.append(f"S2 hallucinated citations: {s2['hallucinated_citations']}/{s2['citations']}, "
                     f"quotes not on page: {s2['quotes_not_on_page']}/{s2['quotes']}")
        lines.append(f"S3 findings rejected by verifier: {s3['rejected_findings']} {s3['rejected_by_rule']}")
    s1 = results["systems"]["S1_rules_only"]
    lines.append("")
    lines.append("S1 per pattern (precision / recall):")
    for p, v in sorted(s1["per_pattern"].items()):
        lines.append(f"  {p:<20} {v['precision'] if v['precision'] is not None else '-'} / "
                     f"{v['recall'] if v['recall'] is not None else '-'}   (tp {v['tp']}, fp {v['fp']}, fn {v['fn']})")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--skip-llm", action="store_true", help="run S1 only")
    ap.add_argument("--out", default=str(OUT))
    args = ap.parse_args(argv)
    llm, reason, embedder = None, "skipped by --skip-llm", None
    if not args.skip_llm:
        from rag.embeddings import default_embedder
        from rag.llm import default_llm
        llm, reason = default_llm()
        embedder, _ = default_embedder()
    results = evaluate(llm, reason, embedder=embedder)
    Path(args.out).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(table(results))
    print(f"\nwritten: {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
