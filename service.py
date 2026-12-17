"""One service used by the API, the Streamlit UI, the extension and the auditor.

scan() runs: ingest -> detectors -> retrieval -> one LLM call per page ->
verifier -> score, and stores a JSON report under .cache/scans/<id>.json.
The scan id is a hash of the pages and options, so the same input gives the
same id (and, with the LLM cache, the same result).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from detectors._common import advertised_price, page_total
from detectors._labels import WORKING_LABELS
from rag.cache import content_hash
from rag.embeddings import default_embedder
from rag.kb_build import KB_DIR, build_kb
from rag.llm import default_llm
from rag.pipeline import analyze
from rag.prompts import LANGUAGES
from rag.retriever import Retriever
from report.annotate import annotate, dom_snippet
from report.drafts import DISCLAIMER, complaint_draft, fair_wording
from report.pdf import build_pdf
from scanner.ingest import IngestError, ingest_files, ingest_pasted, ingest_url, rescan_url
from scanner.models import Journey
from scoring import compute_score, load_config

log = logging.getLogger(__name__)

VERSION = "1.0.0"
TOOL = "FairClick AI"
TAGLINE = "See the trick. Make the choice."
_DEFAULT = object()


def cache_root() -> Path:
    """$FAIRCLICK_CACHE_DIR or ./.cache (scans, feedback, rejected-findings log, LLM/embedding cache)."""
    return Path(os.environ.get("FAIRCLICK_CACHE_DIR", ".cache"))


class ScanError(ValueError):
    """User-facing scan error."""


class ScanService:
    """Holds the knowledge base, retriever and LLM; runs and stores scans."""

    def __init__(self, kb_dir: Path = KB_DIR, llm: Any = _DEFAULT, embedder: Any = _DEFAULT,
                 store_dir: Optional[Path] = None, examples_out: Optional[Path] = None,
                 feedback_log: Optional[Path] = None) -> None:
        self.kb_dir = kb_dir
        self.store_dir = store_dir or cache_root() / "scans"
        self.examples_out = examples_out or (kb_dir / "examples" / "user_confirmed.json")
        self.feedback_log = feedback_log or cache_root() / "feedback.jsonl"
        self._lock = threading.RLock()
        self._reports: dict[str, dict] = {}
        self._html: dict[str, dict[str, str]] = {}
        self.llm_reason: Optional[str] = None
        self.embed_reason: Optional[str] = None
        if llm is _DEFAULT:
            llm, self.llm_reason = default_llm()
        self.llm = llm
        if embedder is _DEFAULT:
            embedder, self.embed_reason = default_embedder()
        self._embedder = embedder
        self.reload_kb()

    # ------------------------------------------------------------ setup
    def reload_kb(self) -> None:
        """(Re)build KB1 and its indexes, e.g. after new guideline files or confirmed examples."""
        with self._lock:
            self.kb = build_kb(self.kb_dir)
            self.retriever = Retriever(self.kb, self._embedder)
            if self.embed_reason:
                self.retriever.warnings.insert(0, self.embed_reason)

    def health(self) -> dict:
        st = self.kb.status
        return {"status": "ok", "version": VERSION, "llm": self.llm is not None, "llm_note": self.llm_reason,
                "retrieval_mode": self.retriever.mode, "embeddings_note": self.embed_reason,
                "kb_pending": st.pending, "kb_message": st.message, "patterns": len(WORKING_LABELS)}

    def patterns(self) -> list[dict]:
        cfg = load_config()
        from report.drafts import FAIR_WORDING
        return [{"label": k, "title": v["title"], "official_name": self.kb.status.mapping.get(k),
                 "display_name": self.kb.display_name(k), "priority": v["priority"], "what": v["what"],
                 "weight": cfg.weights.get(k), "fair_wording": FAIR_WORDING.get(k, ("", ""))[0],
                 "fair_why": FAIR_WORDING.get(k, ("", ""))[1]} for k, v in WORKING_LABELS.items()]

    SAMPLES = {"site_a": ("site_a/*.html", "Mock shop A: electronics"),
               "site_b": ("site_b/*.html", "Mock shop B: travel"),
               "site_c": ("site_c/*.html", "Mock shop C: subscription"),
               "clean_a": ("clean/a_*.html", "Clean shop: electronics"),
               "clean_b": ("clean/b_*.html", "Clean shop: subscription")}

    def samples(self) -> list[dict]:
        root = Path(__file__).resolve().parent / "mockshop"
        return [{"name": k, "label": label} for k, (pat, label) in self.SAMPLES.items() if list(root.glob(pat))]

    def scan_sample(self, name: str, language: str = "en") -> dict:
        if name not in self.SAMPLES:
            raise ScanError("unknown sample")
        root = Path(__file__).resolve().parent / "mockshop"
        files = sorted(root.glob(self.SAMPLES[name][0]))
        return self.scan(files=[(f.name, f.read_bytes()) for f in files], language=language)

    # ------------------------------------------------------------ scanning
    def _journey(self, url: Optional[str], html: Optional[str], files: Optional[list[tuple[str, bytes]]],
                 roles: Optional[dict[str, str]], name: str, rescan_seconds: float, dynamic: bool) -> Journey:
        given = [x for x in (url, html, files) if x]
        if len(given) != 1:
            raise ScanError("Give exactly one of: a URL, pasted HTML, or uploaded files.")
        if url:
            if dynamic:
                from scanner.dynamic import dynamic_journey
                return dynamic_journey(url, rescan_seconds=rescan_seconds)
            if rescan_seconds:
                return rescan_url(url, wait_seconds=rescan_seconds)
            return ingest_url(url)
        if html:
            return ingest_pasted(html, name=name, role=(roles or {}).get(name))
        return ingest_files(files or [], roles=roles)

    def scan(self, url: Optional[str] = None, html: Optional[str] = None,
             files: Optional[list[tuple[str, bytes]]] = None, roles: Optional[dict[str, str]] = None,
             jurisdiction: str = "IN", language: str = "en", name: str = "pasted.html",
             rescan_seconds: float = 0, dynamic: bool = False, sources: Optional[dict[str, str]] = None) -> dict:
        """Run a scan and return the stored report dict."""
        if language not in LANGUAGES:
            raise ScanError(f"Language must be one of {sorted(LANGUAGES)}.")
        try:
            journey = self._journey(url, html, files, roles, name, rescan_seconds, dynamic)
        except IngestError as exc:
            raise ScanError(str(exc)) from exc
        for p in journey.pages:  # live pages captured by the extension: remember the real URL
            url = (sources or {}).get(p.name, "")
            if url.startswith(("https://", "http://")):
                p.source = url
        t0 = time.perf_counter()
        with self._lock:
            result = analyze(journey, self.retriever, self.llm, rejected_log=cache_root() / "rejected_findings.jsonl",
                             llm_unavailable_reason=self.llm_reason, language=language)
        scan_id = content_hash(*(p.html for p in journey.pages), *(p.role for p in journey.pages),
                               jurisdiction, language, self.llm.name if self.llm else "rules")[:12]
        report = self._report(scan_id, journey, result, jurisdiction, language, time.perf_counter() - t0)
        self._store(scan_id, report, {p.page_id: p.html for p in journey.pages})
        return report

    def _report(self, scan_id: str, journey: Journey, result: Any, jurisdiction: str, language: str,
                seconds: float) -> dict:
        html_by_page = {p.page_id: p.html for p in journey.pages}

        def enrich(f: Any) -> dict:
            d = f.to_dict()
            d["dom_snippet"] = dom_snippet(html_by_page.get(f.page_id, ""), f.selector)
            d["fair_wording"] = fair_wording(d)
            return d

        findings = [enrich(f) for f in result.findings]
        low = [enrich(f) for f in result.low_confidence]
        unexplained = [enrich(f) for f in result.unexplained]
        score = compute_score(result.findings)
        provisional = None
        if result.mode != "llm" and unexplained:
            provisional = compute_score(unexplained, provisional=True).to_dict()

        chunks: dict[str, dict] = {}
        for b in result.bundles:
            for h in b.guidelines + b.examples:
                chunks[h.chunk.id] = {"id": h.chunk.id, "kind": h.chunk.kind, "pattern": h.chunk.pattern,
                                      "text": h.chunk.text, "source": h.chunk.source,
                                      "reference": h.chunk.reference,
                                      "placeholder": bool(h.chunk.meta.get("placeholder"))}

        counts: dict[str, dict[str, int]] = {}
        for status, items in (("verified", findings), ("low_confidence", low), ("unexplained", unexplained)):
            for pat, n in Counter(f["pattern"] for f in items).items():
                counts.setdefault(pat, {"verified": 0, "low_confidence": 0, "unexplained": 0})[status] = n

        journey_prices = []
        for p in journey.pages:
            if p.snapshot_of:
                continue
            got = advertised_price(p) if p.role == "product" else page_total(p)
            if got:
                el, amount = got
                journey_prices.append({"page_id": p.page_id, "role": p.role, "amount": amount, "label": el.text[:60]})

        return {
            "id": scan_id, "tool": TOOL, "tagline": TAGLINE, "version": VERSION, "disclaimer": DISCLAIMER,
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "source": journey.source or journey.pages[0].source, "jurisdiction": jurisdiction,
            "language": language,
            "pages": [{"page_id": p.page_id, "role": p.role, "source": p.source, "warnings": p.warnings,
                       "elements": len(p.elements), "snapshot_of": p.snapshot_of} for p in journey.pages],
            "score": score.to_dict(), "provisional_score": provisional,
            "findings": findings, "low_confidence": low, "unexplained": unexplained,
            "rejected": [r.to_dict() for r in result.rejected], "rejected_count": result.rejected_count,
            "dismissed": result.dismissed, "candidates": len(result.candidates),
            "counts_by_pattern": counts, "price_journey": journey_prices, "chunks": chunks,
            "kb_status": self.kb.status.to_dict(), "mode": result.mode, "retrieval_mode": result.retrieval_mode,
            "llm_batches": result.llm_batches, "llm_api_calls": result.llm_api_calls,
            "llm_cache_hits": result.llm_cache_hits, "warnings": result.warnings,
            "seconds": round(seconds, 3),
        }

    # ------------------------------------------------------------ storage
    def _store(self, scan_id: str, report: dict, html: dict[str, str]) -> None:
        with self._lock:
            self._reports[scan_id] = report
            self._html[scan_id] = html
            try:
                self.store_dir.mkdir(parents=True, exist_ok=True)
                (self.store_dir / f"{scan_id}.json").write_text(
                    json.dumps({"report": report, "html": html}, ensure_ascii=False), encoding="utf-8")
            except OSError as exc:
                log.warning("could not store scan %s: %s", scan_id, exc)

    def _load(self, scan_id: str) -> Optional[dict]:
        if scan_id in self._reports:
            return self._reports[scan_id]
        if not scan_id.isalnum():
            return None
        path = self.store_dir / f"{scan_id}.json"
        if not path.is_file():
            return None
        data = json.loads(path.read_text(encoding="utf-8"))
        self._reports[scan_id], self._html[scan_id] = data["report"], data["html"]
        return data["report"]

    def get(self, scan_id: str) -> Optional[dict]:
        return self._load(scan_id)

    def page_url(self, scan_id: str, page_id: str) -> str:
        report = self._load(scan_id) or {}
        return next((p.get("source", "") for p in report.get("pages", []) if p["page_id"] == page_id), "")

    def annotated_page(self, scan_id: str, page_id: str, remote: bool = False) -> Optional[str]:
        report = self._load(scan_id)
        if report is None or page_id not in self._html.get(scan_id, {}):
            return None
        items = [f for f in report["findings"] + report["low_confidence"] + report["unexplained"]
                 if f["page_id"] == page_id]
        return annotate(self._html[scan_id][page_id], items, remote=remote,
                        base_url=self.page_url(scan_id, page_id))

    def pdf(self, scan_id: str) -> Optional[bytes]:
        report = self._load(scan_id)
        return build_pdf(report) if report else None

    def complaint(self, scan_id: str) -> Optional[str]:
        report = self._load(scan_id)
        return complaint_draft(report) if report else None

    # ------------------------------------------------------------ review queue
    def feedback(self, scan_id: str, candidate_id: str, verdict: str, note: str = "") -> dict:
        """Record a reviewer decision. Confirmed findings become new labelled examples."""
        if verdict not in ("confirm", "reject"):
            raise ScanError("verdict must be 'confirm' or 'reject'")
        report = self._load(scan_id)
        if report is None:
            raise ScanError("unknown scan id")
        items = report["findings"] + report["low_confidence"] + report["unexplained"]
        f = next((x for x in items if x["candidate_id"] == candidate_id), None)
        if f is None:
            raise ScanError("unknown candidate id for this scan")
        entry = {"scan_id": scan_id, "candidate_id": candidate_id, "pattern": f["pattern"], "verdict": verdict,
                 "note": note[:500], "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        with self._lock:
            self.feedback_log.parent.mkdir(parents=True, exist_ok=True)
            with self.feedback_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            added = False
            if verdict == "confirm":
                added = self._add_example(f, scan_id)
                if added:
                    self.reload_kb()
        return {**entry, "example_added": added}

    def _add_example(self, f: dict, scan_id: str) -> bool:
        path = self.examples_out
        rows = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []
        ex_id = f"user-{scan_id}-{content_hash(f['candidate_id'])[:8]}"
        if any(r["id"] == ex_id for r in rows):
            return False
        rows.append({"id": ex_id, "pattern": f["pattern"], "text": f["page_quote"][:300],
                     "context": f"confirmed by a reviewer (signal: {f['signal']})", "signal": f["signal"],
                     "note": "reviewer-confirmed example"})
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        return True


_SERVICE: Optional[ScanService] = None


def get_service() -> ScanService:
    """Process-wide default service (real Gemini if GEMINI_API_KEY is set)."""
    global _SERVICE
    if _SERVICE is None:
        _SERVICE = ScanService()
    return _SERVICE
