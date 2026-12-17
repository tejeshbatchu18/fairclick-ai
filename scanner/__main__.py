"""Command-line scan for Stage 1: ingest pages, print elements, chunks and candidates.

    python -m scanner --files tests/fixtures/product.html tests/fixtures/cart.html
    python -m scanner --paste saved_page.html
    python -m scanner --url https://example.com/cart
    python -m scanner --files page.html --json > out.json
    python -m scanner --url https://example.com/deal --rescan 60      # fetch twice, 60 s apart
    python -m scanner --snapshots before.html after.html --seconds 90  # two saved copies
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter

from detectors import run_detectors
from scanner.chunker import build_journey_chunks
from scanner.ingest import IngestError, ingest_files, ingest_pasted, ingest_rescan, ingest_url, rescan_url
from scanner.models import Journey


def _load(args: argparse.Namespace) -> Journey:
    if args.snapshots:
        if not args.seconds:
            raise IngestError("--snapshots needs --seconds (time between the two copies).")
        first, second = (open(f, encoding="utf-8", errors="replace").read() for f in args.snapshots)
        return ingest_rescan(first, second, args.seconds, name=args.snapshots[0].rsplit("/", 1)[-1])
    if args.url and args.dynamic:
        from scanner.dynamic import dynamic_journey
        return dynamic_journey(args.url, rescan_seconds=args.rescan or 0, respect_robots=not args.ignore_robots)
    if args.url and args.rescan:
        return rescan_url(args.url, wait_seconds=args.rescan, respect_robots=not args.ignore_robots)
    if args.url:
        return ingest_url(args.url, respect_robots=not args.ignore_robots)
    if args.paste:
        with open(args.paste, encoding="utf-8", errors="replace") as fh:
            return ingest_pasted(fh.read(), name=args.paste.rsplit("/", 1)[-1])
    return ingest_files(args.files)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m scanner", description="FairClick Stage 1 scanner")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--files", nargs="+", help=".html/.htm pages and optional .css files")
    src.add_argument("--paste", help="a file whose contents are treated as pasted HTML")
    src.add_argument("--url", help="a public http(s) URL")
    src.add_argument("--snapshots", nargs=2, metavar=("BEFORE", "AFTER"),
                     help="two saved copies of the same page, for the countdown re-scan check")
    ap.add_argument("--seconds", type=float, help="seconds between the two --snapshots")
    ap.add_argument("--dynamic", action="store_true", help="with --url: render JavaScript with Playwright")
    ap.add_argument("--rescan", type=float, metavar="SECONDS", help="with --url: fetch again after SECONDS")
    ap.add_argument("--ignore-robots", action="store_true", help="only for your own sites")
    ap.add_argument("--json", action="store_true", help="print chunks and candidates as JSON")
    ap.add_argument("--retrieve", action="store_true",
                    help="Stage 3: retrieve guideline, example and page chunks for each candidate")
    ap.add_argument("--analyze", action="store_true",
                    help="Stage 4: retrieval + one Gemini call per page + verifier (rules only without a key)")
    args = ap.parse_args(argv)

    try:
        journey = _load(args)
    except IngestError as exc:
        print(f"Could not scan: {exc}", file=sys.stderr)
        return 2

    chunks = build_journey_chunks(journey)
    result = run_detectors(journey)
    if args.analyze:
        return _analyze(journey, args.json)
    bundles, retriever = [], None
    if args.retrieve:
        from rag.embeddings import default_embedder
        from rag.kb_build import build_kb
        from rag.retriever import Retriever

        embedder, reason = default_embedder()
        retriever = Retriever(build_kb(), embedder)
        if reason:
            retriever.warnings.insert(0, reason)
        bundles = retriever.retrieve(result.candidates, journey, chunks)
    if args.json:
        json.dump({
            "pages": [{"page_id": p.page_id, "role": p.role, "source": p.source, "warnings": p.warnings,
                       "elements": len(p.elements)} for p in journey],
            "chunks": [c.to_dict() for c in chunks],
            "candidates": [c.to_dict() for c in result.candidates],
            "detector_issues": [i.__dict__ for i in result.issues],
            "retrieval": [b.to_dict() for b in bundles],
            "kb_status": retriever.kb.status.to_dict() if retriever else None,
            "retrieval_warnings": retriever.warnings if retriever else [],
        }, sys.stdout, ensure_ascii=False, indent=2)
        print()
        return 0

    for page in journey:
        cats = Counter(c for e in page.elements if e.visible for c in e.categories)
        hidden = sum(1 for e in page.elements if not e.visible)
        print(f"[{page.role}] {page.page_id}  ({page.source})")
        print(f"  elements: {len(page.elements)} ({hidden} hidden)  " +
              ", ".join(f"{k}={v}" for k, v in sorted(cats.items())))
        for w in page.warnings:
            print(f"  warning: {w}")
    print(f"page chunks: {len(chunks)}")
    print(f"detector candidates: {len(result.candidates)} (detector issues: {len(result.issues)})")
    for c in result.candidates:
        print(f"  {c.detector:<22} {c.page_id:<10} {c.signal:<28} {c.text[:60]!r}")
    if retriever is not None:
        print(f"\nretrieval mode: {retriever.mode}")
        for w in dict.fromkeys(retriever.warnings):
            print(f"  WARNING: {w}")
        for b in bundles:
            print(f"  {b.candidate_id}")
            print(f"    guidelines: {[h.chunk.id for h in b.guidelines]}")
            print(f"    examples:   {[h.chunk.id for h in b.examples]}")
            print(f"    page:       {[h.chunk.id for h in b.page]}")
    return 0


def _analyze(journey: Journey, as_json: bool) -> int:
    """Full Stage 1-4 analysis with the default embedder and LLM."""
    from pathlib import Path

    from rag.embeddings import default_embedder
    from rag.kb_build import build_kb
    from rag.llm import default_llm
    from rag.pipeline import analyze
    from rag.retriever import Retriever

    embedder, emb_reason = default_embedder()
    retriever = Retriever(build_kb(), embedder)
    if emb_reason:
        retriever.warnings.insert(0, emb_reason)
    llm, llm_reason = default_llm()
    import os
    log_path = Path(os.environ.get("FAIRCLICK_CACHE_DIR", ".cache")) / "rejected_findings.jsonl"
    result = analyze(journey, retriever, llm, rejected_log=log_path, llm_unavailable_reason=llm_reason)
    if as_json:
        json.dump(result.to_dict(), sys.stdout, ensure_ascii=False, indent=2)
        print()
        return 0
    print("FairClick AI - possible dark patterns that need review. Not legal advice.")
    print(f"mode: {result.mode}  retrieval: {result.retrieval_mode}  LLM calls: {result.llm_api_calls} "
          f"(cache hits {result.llm_cache_hits})  rejected by verifier: {result.rejected_count}")
    for w in result.warnings:
        print(f"  WARNING: {w}")
    for title, items in (("Verified", result.findings), ("Low confidence (not scored)", result.low_confidence),
                         ("Unexplained (rules only)", result.unexplained)):
        if not items:
            continue
        print(f"\n{title}: {len(items)}")
        for f in items:
            conf = "-" if f.confidence is None else f"{f.confidence:.2f}"
            pending = "  [guideline text pending]" if f.guideline_pending else ""
            print(f"  [{f.page_id}] {f.display_name}  conf {conf}{pending}")
            print(f"     quote: {f.page_quote[:90]!r}")
            print(f"     why:   {f.explanation}")
            print(f"     tip:   {f.user_advice}")
    if result.rejected:
        print(f"\nRejected by verifier: {result.rejected_count} (logged to {log_path})")
        for r in result.rejected:
            print(f"  {r.rule}: {r.candidate_id}: {r.reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
